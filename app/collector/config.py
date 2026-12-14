"""Konfiguration aller Quellen: Validierung, letzte gültige Fassung, atomares Schreiben."""
import copy
import json
import logging
import math
import os
from datetime import datetime
from pathlib import Path

from .clock import in_quiet_hours

log = logging.getLogger(__name__)

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
DEFAULT_QUIET_HOURS = (22, 6)
DB_FILE = DATA_DIR / "wohnungsmonitor.db"
LOG_FILE = DATA_DIR / "crawler.log"
HEARTBEAT_FILE = DATA_DIR / "collector.heartbeat"

# Anzeige-Reihenfolge im Dashboard = Reihenfolge dieses Dictionarys
SOURCE_LABELS = {
    "kleinanzeigen": "Kleinanzeigen",
    "gewobag": "Gewobag",
    "howoge": "HOWOGE",
    "inberlinwohnen": "inberlinwohnen",
    "vonovia": "Vonovia",
    "deutschewohnen": "Deutsche Wohnen",
    "adler": "Adler",
    "immoscout24": "ImmoScout24",
}

# Postleitzahlen von Prenzlauer Berg und Umgebung (Standard-Gebiet der Vermieter-Quellen)
DEFAULT_TARGET_PLZ = [
    "10405", "10407", "10409", "10435", "10437", "10439", "10115", "10117", "10119",
    "10178", "10179", "13347", "13349", "13351", "13353", "13355", "13357", "13359",
    "13086", "13088", "13089", "13156", "13158", "13187", "13189", "10243", "10245",
    "10247", "10249", "10365", "10367", "10369",
]

CONFIG_FILENAMES = {
    "kleinanzeigen": "config.json",
    "gewobag": "gewobag_config.json",
    "howoge": "howoge_config.json",
    "inberlinwohnen": "inberlinwohnen_config.json",
    "vonovia": "vonovia_config.json",
    "deutschewohnen": "deutschewohnen_config.json",
    "adler": "adler_config.json",
    "immoscout24": "immoscout24_config.json",
}

DEFAULT_CONFIGS: dict[str, dict] = {
    "kleinanzeigen": {
        "searches": [
            {
                "name": "Berlin – 3-5 Zimmer",
                "postal_code": "10437",
                "location_id": "3491",   # Kleinanzeigen interne Orts-ID (aus der Such-URL ablesen)
                "category_id": "203",    # Wohnungen mieten
                "radius_km": 5,
                "min_rooms": 3,
                "max_rooms": 5,
                "no_swap": True,
                "max_distance_km": 5,
            }
        ],
        "check_interval_seconds": 300,
        "housekeeping_hour": 2,
    },
    "gewobag": {
        "searches": [
            {
                "name": "Gewobag – Friedrichshain/Pankow",
                "bezirke": [
                    "friedrichshain-kreuzberg-friedrichshain",
                    "pankow",
                    "pankow-prenzlauer-berg",
                    "pankow-rosenthal",
                    "pankow-weissensee",
                ],
                "zimmer_von": 3,
            }
        ]
    },
    "howoge": {
        "searches": [
            {
                "name": "Berlin – 3 Zimmer",
                "kiez": ["Friedrichshain-Kreuzberg", "Mitte", "Pankow"],
                "min_rooms": 3,
                "max_rooms": 6,
                "wbs": "nein",
            }
        ],
        "check_interval_seconds": 300,
    },
    "inberlinwohnen": {
        "searches": [
            {
                "name": "Landeseigene – ab 3 Zimmer",
                "bezirke": ["Friedrichshain-Kreuzberg", "Mitte", "Pankow"],
                "zimmer_von": 3,
                "wbs": "nein",
            }
        ],
        "check_interval_seconds": 300,
    },
    "vonovia": {
        "searches": [{"name": "Vonovia – Prenzlauer Berg und Umgebung",
                      "plz": list(DEFAULT_TARGET_PLZ), "min_rooms": 3}],
        "check_interval_seconds": 1050,
    },
    "deutschewohnen": {
        "searches": [{"name": "Deutsche Wohnen – Prenzlauer Berg und Umgebung",
                      "plz": list(DEFAULT_TARGET_PLZ), "min_rooms": 3}],
        "check_interval_seconds": 1050,
    },
    "adler": {
        "searches": [{"name": "Adler – Prenzlauer Berg und Umgebung",
                      "plz": list(DEFAULT_TARGET_PLZ), "min_rooms": 3}],
        "check_interval_seconds": 600,
    },
    "immoscout24": {
        "searches": [{"name": "ImmoScout24 – Prenzlauer Berg und Umgebung",
                      "plz": list(DEFAULT_TARGET_PLZ), "min_rooms": 3}],
        "check_interval_seconds": 600,
        "housekeeping_hour": 2,
    },
}


MAX_INTERVAL_SECONDS = 86400


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_hour(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 23


# immoscout24: 430 × 0,7 (Jitter des Runners) ≥ 300 s kürzester Abstand.
# Quellen mit Mindesttakt: Vonovia und Deutsche Wohnen (Zugangsschlüssel-Abruf), ImmoScout24 (inoffizielle Schnittstelle)
MIN_INTERVAL_BY_SOURCE = {"vonovia": 900, "deutschewohnen": 900, "immoscout24": 430}


def validate_config(cfg: object, source: str) -> str | None:
    """Deutscher Fehlertext oder None, wenn die Konfiguration brauchbar ist."""
    if not isinstance(cfg, dict):
        return "Die Konfiguration muss ein JSON-Objekt sein."
    searches = cfg.get("searches")
    if not isinstance(searches, list):
        return "Das Feld 'searches' fehlt oder ist keine Liste."
    seen = set()
    for i, search in enumerate(searches, 1):
        if not isinstance(search, dict):
            return f"Suche {i} in 'searches' ist kein Objekt."
        name = search.get("name")
        if not isinstance(name, str) or not name.strip():
            return f"Suche {i} in 'searches' hat keinen Namen ('name')."
        if name in seen:
            return f"Der Suchname '{name}' in 'searches' kommt mehrfach vor."
        seen.add(name)
    if "check_interval_seconds" in cfg:
        value = cfg["check_interval_seconds"]
        if (not _is_number(value) or value < 60 or value > MAX_INTERVAL_SECONDS
                or not math.isfinite(value)):
            return (f"Das Feld 'check_interval_seconds' muss eine Zahl von mindestens 60 "
                    f"und höchstens {MAX_INTERVAL_SECONDS} (ein Tag) sein.")
        minimum = MIN_INTERVAL_BY_SOURCE.get(source)
        if minimum and value < minimum:
            return (f"Das Feld 'check_interval_seconds' muss für diese Quelle mindestens "
                    f"{minimum} betragen (inoffizielle Schnittstelle, mäßige Frequenz).")
    if "quiet_hours" in cfg:
        value = cfg["quiet_hours"]
        if not (isinstance(value, list) and len(value) == 2
                and all(_is_hour(h) for h in value)):
            return "Das Feld 'quiet_hours' muss eine Liste aus zwei Stunden (0-23) sein."
    if "housekeeping_hour" in cfg:
        hour = cfg["housekeeping_hour"]
        if not _is_hour(hour):
            return "Das Feld 'housekeeping_hour' muss eine ganze Zahl von 0 bis 23 sein."
        quiet = tuple(cfg.get("quiet_hours", DEFAULT_QUIET_HOURS))
        if not in_quiet_hours(datetime(2000, 1, 1, hour), quiet):
            return (f"Das Feld 'housekeeping_hour' ({hour}) liegt außerhalb der Nachtruhe "
                    f"({quiet[0]}-{quiet[1]} Uhr) und würde nie ausgeführt.")
    return None


def write_config_atomic(path: Path, cfg: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _is_legacy_gewobag(search: object) -> bool:
    return isinstance(search, dict) and search.get("source") == "gewobag"


class ConfigCache:
    """Liest die Config-Dateien und merkt sich je Quelle die letzte gültige Fassung."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self._last_valid: dict[str, dict] = {}

    def _fallback(self, source: str) -> dict:
        return copy.deepcopy(self._last_valid.get(source, DEFAULT_CONFIGS[source]))

    def load(self, source: str) -> tuple[dict, str | None]:
        path = self.data_dir / CONFIG_FILENAMES[source]
        if not path.exists():
            default = copy.deepcopy(DEFAULT_CONFIGS[source])
            write_config_atomic(path, default)
            self._last_valid[source] = default
            return copy.deepcopy(default), None
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return self._fallback(source), f"{path.name} ist nicht lesbar: {exc}"
        error = validate_config(cfg, source)
        if error:
            return self._fallback(source), f"{path.name}: {error}"
        if source == "kleinanzeigen":
            for search in cfg["searches"]:
                if _is_legacy_gewobag(search):
                    log.warning("Suche '%s' in %s hat source=gewobag und wird nicht mehr "
                                "ausgeführt (Gewobag nutzt gewobag_config.json).",
                                search["name"], path.name)
        self._last_valid[source] = copy.deepcopy(cfg)
        return cfg, None


def settings(cfg: dict, source: str) -> dict:
    default_interval = DEFAULT_CONFIGS.get(source, {}).get("check_interval_seconds", 300)
    quiet = cfg.get("quiet_hours")
    # Altlast "source": "gewobag" gibt es nur in config.json (kleinanzeigen)
    searches = [s for s in cfg["searches"]
                if source != "kleinanzeigen" or not _is_legacy_gewobag(s)]
    return {
        "interval": cfg.get("check_interval_seconds", default_interval),
        "quiet": tuple(quiet) if quiet is not None else DEFAULT_QUIET_HOURS,
        "hk_hour": cfg.get("housekeeping_hour", 2),
        "searches": searches,
    }
