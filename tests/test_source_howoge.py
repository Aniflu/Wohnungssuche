# Fixture aufgenommen am 2026-12-14 (howoge.de, immoList mit kiez=[Friedrichshain-Kreuzberg, Mitte,
# Pankow], wbs=nein): 4 Objekte (rooms 2, 3, 3, 3); nur der Schlüssel "immoobjects" wurde behalten.
import json
import logging
from pathlib import Path

import requests
from conftest import raises, returns

from collector.sources import SOURCES, base, howoge

FIXTURE = (Path(__file__).parent / "fixtures" / "howoge_immolist.json").read_text(encoding="utf-8")
SEARCH = {"name": "H", "kiez": ["Mitte"]}
KEYS = {"id", "source", "title", "price", "location", "description", "url", "image", "search_name"}


def test_registry_and_constants():
    assert SOURCES["howoge"] is howoge
    assert howoge.NAME == "howoge" and howoge.INVENTORY_MODE == "complete"
    assert not hasattr(howoge, "check_alive")


def test_parse_filters_rooms_locally():
    listings, raw, ok = howoge.parse(FIXTURE, {**SEARCH, "min_rooms": 3, "max_rooms": 6})
    assert ok and raw == 4 and len(listings) == 3
    listings, raw, _ = howoge.parse(FIXTURE, {**SEARCH, "min_rooms": 3, "max_rooms": 3})
    assert raw == 4 and len(listings) == 3
    listings, raw, _ = howoge.parse(FIXTURE, SEARCH)
    assert raw == 4 and len(listings) == 4


def test_fields_and_absolute_urls():
    listings, _, _ = howoge.parse(FIXTURE, SEARCH)
    uids = [o["uid"] for o in json.loads(FIXTURE)["immoobjects"]]
    assert [l["id"] for l in listings] == [f"howoge-{u}" for u in uids]
    for l in listings:
        assert set(l) == KEYS and l["source"] == "howoge" and l["search_name"] == "H"
        assert l["url"].startswith("https://www.howoge.de")
        assert l["image"].startswith("https://www.howoge.de")
        assert l["title"] and l["location"] and l["price"].endswith(" €")


def test_empty_stock_is_ok():
    assert howoge.parse('{"immoobjects": []}', SEARCH) == ([], 0, True)


def test_html_or_other_json_is_not_ok():
    for text in ("<html>", '{"error": 1}', "[]", "", '{"immoobjects": null}', '{"immoobjects": {}}'):
        assert howoge.parse(text, SEARCH) == ([], 0, False), text


def test_objects_without_uid_or_rooms_are_skipped():
    objs = [
        {"uid": 1, "rooms": 3, "link": "/a", "image": "/i"},
        {"rooms": 3},
        {"uid": None, "rooms": 3},
        {"uid": 2},
        {"uid": 3, "rooms": "viele"},
        {"uid": 4, "rooms": "2.5"},
    ]
    listings, raw, ok = howoge.parse(json.dumps({"immoobjects": objs}), SEARCH)
    assert ok and raw == 6
    assert [l["id"] for l in listings] == ["howoge-1", "howoge-4"]


def test_wbs_is_filtered_locally_because_the_server_ignores_it():
    # Geprüft am 2026-12-14: der Endpoint liefert mit wbs=nein, wbs=ja und ohne
    # wbs dieselben 52 Objekte; jedes Objekt trägt aber ein eigenes Feld "wbs".
    def ids(search):
        return [l["id"] for l in howoge.parse(FIXTURE, {**SEARCH, **search})[0]]

    assert ids({"wbs": "nein"}) == ["howoge-8483", "howoge-10418"]
    assert ids({"wbs": "ja"}) == ["howoge-10309", "howoge-10490"]
    assert len(ids({})) == 4 and len(ids({"wbs": ""})) == 4
    assert howoge.parse(FIXTURE, {**SEARCH, "wbs": "nein"})[1] == 4      # Rohanzahl bleibt


def test_object_without_readable_wbs_field_is_kept():
    objs = [{"uid": 1, "rooms": 3}, {"uid": 2, "rooms": 3, "wbs": None},
            {"uid": 3, "rooms": 3, "wbs": "unbekannt"}, {"uid": 4, "rooms": 3, "wbs": "JA "}]
    listings, _, _ = howoge.parse(json.dumps({"immoobjects": objs}), {**SEARCH, "wbs": "nein"})
    assert [l["id"] for l in listings] == ["howoge-1", "howoge-2", "howoge-3"]


def test_fetch_request_and_success(monkeypatch):
    seen = {}

    def fake_get(url, **k):
        seen.update(url=url, **k)
        return returns(text=FIXTURE)()

    monkeypatch.setattr(howoge.requests, "get", fake_get)
    res = howoge.fetch({**SEARCH, "wbs": "nein", "min_rooms": 3})
    assert seen["url"] == "https://www.howoge.de/" and seen["timeout"] == 20
    assert seen["params"]["tx_howrealestate_json_list[kiez][]"] == ["Mitte"]
    assert seen["params"]["tx_howrealestate_json_list[wbs]"] == "nein"
    assert seen["params"]["type"] == "999"
    assert (res.raw_count, len(res.listings), res.http_status, res.page_ok) == (4, 1, 200, True)
    assert res.listings[0]["id"] == "howoge-10418"
    assert res.outcome == "ok"


def test_kiez_as_string_and_fetch_errors_never_raise(monkeypatch):
    seen = {}

    def fake_get(url, **k):
        seen.update(k)
        return returns(text='{"error": 1}')()

    monkeypatch.setattr(howoge.requests, "get", fake_get)
    res = howoge.fetch({"name": "x", "kiez": "Mitte"})
    assert isinstance(res, base.FetchResult) and res.outcome == "suspect"
    assert seen["params"]["tx_howrealestate_json_list[kiez][]"] == "Mitte"

    monkeypatch.setattr(howoge.requests, "get", raises(requests.ConnectionError("down")))
    res = howoge.fetch({"name": "x", "kiez": "Mitte"})
    assert res.outcome == "error" and "down" in res.error and res.listings == []

    monkeypatch.setattr(howoge.requests, "get", returns(status=503))
    res = howoge.fetch(SEARCH)
    assert (res.error, res.http_status, res.outcome) == ("HTTP 503", 503, "error")


def test_all_objects_unreadable_is_not_ok(caplog):
    text = json.dumps({"immoobjects": [{"rooms": 3}, {"uid": None, "rooms": 3}]})
    with caplog.at_level(logging.WARNING):
        assert howoge.parse(text, SEARCH) == ([], 0, False)
    assert "2 Objekte nicht lesbar" in caplog.text


def test_some_unreadable_objects_warn_once_but_ok(caplog):
    text = json.dumps({"immoobjects": [{"uid": 1, "rooms": 3}, {"rooms": 3}, {"uid": 2, "rooms": 3}, "x"]})
    with caplog.at_level(logging.WARNING):
        listings, raw, ok = howoge.parse(text, SEARCH)
    assert ok and raw == 4 and len(listings) == 2
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "2 Objekte nicht lesbar" in warnings[0].getMessage()


def test_objects_filtered_by_rooms_or_wbs_count_as_readable():
    objs = [{"uid": 1, "rooms": 1, "wbs": "ja"}, {"uid": 2, "rooms": 1, "wbs": "ja"}]
    listings, raw, ok = howoge.parse(json.dumps({"immoobjects": objs}), {**SEARCH, "min_rooms": 3})
    assert (listings, raw, ok) == ([], 2, True)
    listings, raw, ok = howoge.parse(json.dumps({"immoobjects": objs}), {**SEARCH, "wbs": "nein"})
    assert (listings, raw, ok) == ([], 2, True)
