import copy
import json
import logging

import pytest

from collector.sources import SOURCES

from collector.config import (CONFIG_FILENAMES, DEFAULT_CONFIGS, DEFAULT_TARGET_PLZ,
                              SOURCE_LABELS, ConfigCache,
                              settings, validate_config, write_config_atomic)

LIVE_CONFIGS = {
    "kleinanzeigen": {"check_interval_seconds": 300, "housekeeping_hour": 2, "max_listings_stored": 500, "searches": [{"category_id": "203", "keywords": "", "location_id": "3491", "max_distance_km": 3, "max_rooms": 5, "min_rooms": 3, "name": "Prenzlauer Berg 10437 – 3-5 Zimmer, 5km, keine Tausch", "no_swap": True, "postal_code": "10437", "radius_km": 5}], "user_agent": "Mozilla/5.0"},
    "gewobag": {"searches": [{"name": "Gewobag – Friedrichshain/Pankow", "bezirke": ["friedrichshain-kreuzberg-friedrichshain", "pankow", "pankow-prenzlauer-berg", "pankow-rosenthal", "pankow-weissensee"], "zimmer_von": 3}]},
    "howoge": {"searches": [{"name": "Berlin – 3 Zimmer", "kiez": ["Friedrichshain-Kreuzberg", "Mitte", "Pankow"], "min_rooms": 3, "max_rooms": 6, "wbs": "nein"}], "check_interval_seconds": 300},
    "inberlinwohnen": {"searches": [{"name": "Landeseigene – ab 3 Zimmer", "bezirke": ["Friedrichshain-Kreuzberg", "Mitte", "Pankow"], "zimmer_von": 3, "wbs": "nein"}], "check_interval_seconds": 300},
}


@pytest.mark.parametrize("source", LIVE_CONFIGS)
def test_valid_live_configs_pass(source):
    assert validate_config(LIVE_CONFIGS[source], source) is None


@pytest.mark.parametrize("source", CONFIG_FILENAMES)
def test_default_configs_are_valid(source):
    assert validate_config(DEFAULT_CONFIGS[source], source) is None


def test_inberlinwohnen_default_config():
    cfg = DEFAULT_CONFIGS["inberlinwohnen"]
    assert cfg == {"searches": [{"name": "Landeseigene – ab 3 Zimmer",
                                 "bezirke": ["Friedrichshain-Kreuzberg", "Mitte", "Pankow"],
                                 "zimmer_von": 3, "wbs": "nein"}],
                   "check_interval_seconds": 300}


@pytest.mark.parametrize("cfg", [
    [],
    None,
    {},
    {"searches": {}},
    {"searches": [{}]},
    {"searches": [{"name": "a"}, {"name": "a"}]},
    {"searches": [], "check_interval_seconds": 5},
    {"searches": [], "check_interval_seconds": True},
    {"searches": [], "check_interval_seconds": 1e15},
    {"searches": [], "check_interval_seconds": 86401},
    {"searches": [], "check_interval_seconds": 10**400},
    {"searches": [], "quiet_hours": [22]},
    {"searches": [], "quiet_hours": [True, 6]},
    {"searches": [], "quiet_hours": [22, 24]},
    {"searches": [], "housekeeping_hour": 24},
    {"searches": [], "housekeeping_hour": True},
])
def test_validation_messages(cfg):
    msg = validate_config(cfg, "kleinanzeigen")
    assert isinstance(msg, str) and msg


def test_interval_upper_bound_is_one_day():
    assert validate_config({"searches": [], "check_interval_seconds": 86400}, "kleinanzeigen") is None
    assert "höchstens 86400" in validate_config(
        {"searches": [], "check_interval_seconds": 10**400}, "kleinanzeigen")


def test_missing_file_is_created_from_default(tmp_path):
    cfg, err = ConfigCache(tmp_path).load("howoge")
    assert err is None
    assert cfg == DEFAULT_CONFIGS["howoge"]
    on_disk = json.loads((tmp_path / "howoge_config.json").read_text())
    assert on_disk == DEFAULT_CONFIGS["howoge"]


def test_invalid_json_returns_last_valid_and_error(tmp_path):
    path = tmp_path / "gewobag_config.json"
    write_config_atomic(path, LIVE_CONFIGS["gewobag"])
    cache = ConfigCache(tmp_path)
    first, err = cache.load("gewobag")
    assert err is None
    path.write_text('{"searches": [')
    second, err = cache.load("gewobag")
    assert second == first == LIVE_CONFIGS["gewobag"]
    assert err


def test_invalid_without_history_falls_back_to_default(tmp_path):
    (tmp_path / "howoge_config.json").write_text('{"searches": {}}')
    cfg, err = ConfigCache(tmp_path).load("howoge")
    assert cfg == DEFAULT_CONFIGS["howoge"]
    assert err


def test_recovers_when_file_is_fixed(tmp_path):
    path = tmp_path / "gewobag_config.json"
    path.write_text("kaputt")
    cache = ConfigCache(tmp_path)
    assert cache.load("gewobag")[1]
    write_config_atomic(path, LIVE_CONFIGS["gewobag"])
    cfg, err = cache.load("gewobag")
    assert err is None
    assert cfg == LIVE_CONFIGS["gewobag"]


def test_atomic_write_leaves_no_tmp_file(tmp_path):
    path = tmp_path / "config.json"
    write_config_atomic(path, {"searches": []})
    assert json.loads(path.read_text()) == {"searches": []}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]


def test_settings_defaults():
    s = settings({"searches": []}, "kleinanzeigen")
    assert s["interval"] == 300
    assert s["quiet"] == (22, 6)
    assert s["hk_hour"] == 2
    assert s["searches"] == []


def test_settings_reads_values():
    s = settings({"searches": [{"name": "a"}], "check_interval_seconds": 120,
                  "quiet_hours": [23, 5], "housekeeping_hour": 3},
                 "kleinanzeigen")
    assert (s["interval"], s["quiet"], s["hk_hour"]) == (120, (23, 5), 3)


def _legacy_cfg():
    cfg = copy.deepcopy(LIVE_CONFIGS["kleinanzeigen"])
    cfg["searches"].append({"name": "Altlast", "source": "gewobag"})
    return cfg


def test_legacy_gewobag_entry_in_config_json_is_dropped(tmp_path, caplog):
    cfg = _legacy_cfg()
    assert validate_config(cfg, "kleinanzeigen") is None
    assert [s["name"] for s in settings(cfg, "kleinanzeigen")["searches"]] == [
        LIVE_CONFIGS["kleinanzeigen"]["searches"][0]["name"]]
    write_config_atomic(tmp_path / "config.json", cfg)
    with caplog.at_level(logging.WARNING):
        ConfigCache(tmp_path).load("kleinanzeigen")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "Altlast" in warnings[0].getMessage()


@pytest.mark.parametrize("source,interval", [("vonovia", 1050), ("deutschewohnen", 1050),
                                             ("adler", 600), ("immoscout24", 600)])
def test_new_default_configs_are_valid_and_written(tmp_path, source, interval):
    cfg, err = ConfigCache(tmp_path).load(source)
    assert err is None and (tmp_path / CONFIG_FILENAMES[source]).exists()
    s = settings(cfg, source)
    assert s["searches"][0]["plz"] == DEFAULT_TARGET_PLZ and s["searches"][0]["min_rooms"] == 3
    assert s["interval"] == interval


def test_immoscout24_default_config_has_no_keyword_override():
    cfg = DEFAULT_CONFIGS["immoscout24"]
    assert cfg == {"searches": [{"name": "ImmoScout24 – Prenzlauer Berg und Umgebung",
                                 "plz": list(DEFAULT_TARGET_PLZ), "min_rooms": 3}],
                   "check_interval_seconds": 600, "housekeeping_hour": 2}
    assert "exclude_keywords" not in cfg["searches"][0]


def test_immoscout24_interval_floor():
    cfg = {"searches": [], "check_interval_seconds": 429}
    msg = validate_config(cfg, "immoscout24")
    assert msg and "430" in msg
    assert validate_config({**cfg, "check_interval_seconds": 430}, "immoscout24") is None


def test_every_source_has_label_config_and_module():
    assert set(SOURCE_LABELS) == set(CONFIG_FILENAMES) == set(SOURCES)


@pytest.mark.parametrize("source", ["vonovia", "deutschewohnen"])
def test_landlord_interval_below_900_is_rejected(source):
    cfg = {"searches": [], "check_interval_seconds": 600}
    assert validate_config(cfg, source) is not None
    assert "900" in validate_config(cfg, source)
    assert validate_config({**cfg, "check_interval_seconds": 900}, source) is None
    assert validate_config(cfg, "adler") is None
    assert validate_config(cfg, "kleinanzeigen") is None


@pytest.mark.parametrize("source,expected", [("vonovia", 1050), ("deutschewohnen", 1050),
                                             ("adler", 600), ("howoge", 300),
                                             ("immoscout24", 600)])
def test_settings_default_interval_per_source(source, expected):
    assert settings({"searches": []}, source)["interval"] == expected


def test_cache_falls_back_when_landlord_interval_too_fast(tmp_path):
    (tmp_path / "vonovia_config.json").write_text('{"searches": [], "check_interval_seconds": 120}')
    cfg, err = ConfigCache(tmp_path).load("vonovia")
    assert err and cfg["check_interval_seconds"] == 1050


def test_source_is_required():
    with pytest.raises(TypeError):
        validate_config({"searches": []})
    with pytest.raises(TypeError):
        settings({"searches": []})


def test_legacy_gewobag_entry_is_kept_outside_kleinanzeigen():
    cfg = {"searches": [{"name": "a", "source": "gewobag"}, {"name": "b"}]}
    assert [s["name"] for s in settings(cfg, "gewobag")["searches"]] == ["a", "b"]
    assert [s["name"] for s in settings(cfg, "kleinanzeigen")["searches"]] == ["b"]


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_non_finite_interval_is_rejected(value):
    assert validate_config({"searches": [], "check_interval_seconds": value},
                           "kleinanzeigen")


def test_housekeeping_hour_must_be_in_quiet_hours():
    base = {"searches": []}
    assert validate_config({**base, "housekeeping_hour": 2}, "adler") is None
    msg = validate_config({**base, "housekeeping_hour": 12}, "adler")
    assert msg and "außerhalb der Nachtruhe" in msg and "nie ausgeführt" in msg
    cfg = {**base, "housekeeping_hour": 12, "quiet_hours": [10, 14]}
    assert validate_config(cfg, "adler") is None
    assert validate_config({**base, "housekeeping_hour": 3, "quiet_hours": [10, 14]},
                           "adler")
    # Start == Ende: keine Nachtruhe, Housekeeping nie
    assert validate_config({**base, "housekeeping_hour": 2, "quiet_hours": [5, 5]},
                           "adler")
