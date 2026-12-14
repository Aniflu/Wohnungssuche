"""Quelle howoge.de (immoList-Endpoint, JSON). Gesamtbestand: der Endpoint
liefert immer den kompletten aktuell passenden Bestand (`page`/`limit` werden
vom Server ignoriert und daher nicht mitgeschickt), Fehlendes gilt als entfernt.

Die Zimmerzahl kennt der Server nur als exakten Wert, nicht als Bereich –
min_rooms/max_rooms werden deshalb lokal in parse() gefiltert.

Den Parameter wbs ignoriert der Server (geprüft am 2026-12-14: wbs=nein,
wbs=ja und ohne wbs liefern dieselben 52 Objekte). Jedes Objekt trägt aber ein
eigenes Feld "wbs" ("ja"/"nein"), nach dem parse() lokal filtert."""

import json
import logging

import requests

from collector.sources.base import FetchResult

log = logging.getLogger(__name__)

NAME = "howoge"
INVENTORY_MODE = "complete"

BASE_URL = "https://www.howoge.de/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "de-DE,de;q=0.9",
}


def _absolutize(path: str) -> str:
    return f"https://www.howoge.de{path}" if path.startswith("/") else path


def _to_listing(obj: dict, search: dict) -> dict:
    features = ", ".join(obj.get("features", []))
    notice = (obj.get("notice") or "").strip()
    description = f"{notice} – {features}" if notice and features else (notice or features)
    return {
        "id": f"howoge-{obj['uid']}",
        "source": NAME,
        "title": obj.get("title", "–"),
        "price": f"{obj.get('rent', '')} €".strip(),
        "location": obj.get("district", ""),
        "description": description,
        "url": _absolutize(obj.get("link", "")),
        "image": _absolutize(obj.get("image", "")),
        "search_name": search.get("name", ""),
    }


def _wbs_matches(obj: dict, wanted: str) -> bool:
    """Lokaler WBS-Filter. Ohne Wunsch ("ja"/"nein") oder ohne lesbares Feld
    am Objekt bleibt das Inserat drin – lieber eins zu viel als eins verpasst."""
    if wanted not in ("ja", "nein"):
        return True
    value = obj.get("wbs")
    actual = value.strip().lower() if isinstance(value, str) else None
    return actual not in ("ja", "nein") or actual == wanted


def parse(text: str, search: dict) -> tuple[list, int, bool]:
    """Liest die immoList-Antwort. Gibt (Inserate nach Zimmerfilter, Rohanzahl
    vor dem Filter, page_ok) zurück. page_ok heißt: gültiges JSON-Objekt mit
    der Liste `immoobjects` – ein leerer Bestand ist also in Ordnung, eine
    HTML-Fehlerseite oder anderes JSON nicht."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return [], 0, False
    objects = data.get("immoobjects") if isinstance(data, dict) else None
    if not isinstance(objects, list):
        return [], 0, False

    min_rooms = search.get("min_rooms", 1)
    max_rooms = search.get("max_rooms", 99)
    wbs = search.get("wbs")
    listings = []
    readable = 0
    unreadable = 0
    for obj in objects:
        try:
            if not isinstance(obj, dict) or obj.get("uid") is None:
                raise ValueError("uid fehlt")
            rooms = obj.get("rooms")
            if rooms is None:
                raise ValueError("rooms fehlt")
            rooms = float(rooms)
            listing = _to_listing(obj, search)
        except Exception as e:
            unreadable += 1
            log.debug(f"[{NAME}] Objekt nicht lesbar: {e}")
            continue
        readable += 1
        if min_rooms <= rooms <= max_rooms and _wbs_matches(obj, wbs):
            listings.append(listing)
    name = search.get("name")
    if unreadable:
        log.warning(f"[{NAME}] [{name}] {unreadable} Objekte nicht lesbar")
    if objects and not readable:
        log.warning(f"[{NAME}] [{name}] {len(objects)} Objekte, aber keines lesbar – Formatwechsel?")
        return [], 0, False
    return listings, len(objects), True


def fetch(search: dict) -> FetchResult:
    """Ruft eine Suche ab (ein Request). Wirft nie: jeder Fehler wird zum
    FetchResult. Leeres/fehlendes kiez bzw. wbs heißt "kein Filter"."""
    name = search.get("name")
    try:
        params = {
            # type=999 ist HOWOGEs TYPO3-eID/Ajax-Schalter: damit liefert der
            # Endpoint JSON statt der kompletten HTML-Seite.
            "type": "999",
            "tx_howrealestate_json_list[action]": "immoList",
        }
        if search.get("kiez"):
            params["tx_howrealestate_json_list[kiez][]"] = search["kiez"]
        if search.get("wbs"):
            params["tx_howrealestate_json_list[wbs]"] = search["wbs"]

        resp = requests.get(BASE_URL, params=params, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            log.warning(f"[{NAME}] [{name}] HTTP {resp.status_code}")
            return FetchResult.failed(f"HTTP {resp.status_code}", http_status=resp.status_code)

        listings, raw_count, page_ok = parse(resp.text, search)
        if not page_ok:
            log.warning(f"[{NAME}] [{name}] Antwort ohne immoobjects-Liste ({len(resp.text)} Zeichen)")
        log.info(f"[{NAME}] [{name}] {len(listings)}/{raw_count} Inserate nach Filtern")
        return FetchResult(listings, raw_count, 200, page_ok)
    except Exception as e:
        log.warning(f"[{NAME}] [{name}] Abruf fehlgeschlagen: {e}")
        return FetchResult.failed(f"{type(e).__name__}: {e}")
