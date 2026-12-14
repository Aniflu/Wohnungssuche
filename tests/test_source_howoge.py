# Fixture aufgenommen am 2026-12-14 (howoge.de, immoList mit kiez=[Friedrichshain-Kreuzberg, Mitte,
# Pankow], wbs=nein): 4 Objekte (rooms 2, 3, 3, 3); nur der Schlüssel "immoobjects" wurde behalten.
import json
from pathlib import Path

import requests
from conftest import raises, returns

from collector.sources import SOURCES, base, howoge

FIXTURE = (Path(__file__).parent / "fixtures" / "howoge_immolist.json").read_text(encoding="utf-8")
SEARCH = {"name": "H", "kiez": ["Mitte"], "wbs": "nein"}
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


def test_fetch_request_and_success(monkeypatch):
    seen = {}

    def fake_get(url, **k):
        seen.update(url=url, **k)
        return returns(text=FIXTURE)()

    monkeypatch.setattr(howoge.requests, "get", fake_get)
    res = howoge.fetch({**SEARCH, "min_rooms": 3})
    assert seen["url"] == "https://www.howoge.de/" and seen["timeout"] == 20
    assert seen["params"]["tx_howrealestate_json_list[kiez][]"] == ["Mitte"]
    assert seen["params"]["tx_howrealestate_json_list[wbs]"] == "nein"
    assert seen["params"]["type"] == "999"
    assert (res.raw_count, len(res.listings), res.http_status, res.page_ok) == (4, 3, 200, True)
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
