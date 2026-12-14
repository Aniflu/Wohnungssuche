# Fixture aufgenommen am 2026-12-14 (ImmoScout24-App-API, Berlin, Miete, 100 von 2064 Treffern).
import json
import logging
import re
from pathlib import Path

import pytest
import requests
from conftest import capture_get, capture_post, raises

from collector.sources import immoscout24

FIXTURES = Path(__file__).parent / "fixtures"
DATA = (FIXTURES / "immoscout24_list.json").read_text(encoding="utf-8")
ALL = {"name": "I", "plz": []}


def test_constants():
    assert immoscout24.NAME == "immoscout24" and immoscout24.INVENTORY_MODE == "partial"


def test_first_entry_fields():
    listings, raw, ok = immoscout24.parse(DATA, {**ALL, "exclude_keywords": []})
    assert ok and raw == 100
    l = next(x for x in listings if x["id"] == "immoscout24-173558850")
    assert l["price"] == "1.400 € warm"
    assert l["location"] == "Afrikanische Straße 120, 13351 Berlin, Wedding"
    assert l["description"] == "3 Zimmer, 71 m² · gewerblich"
    assert l["url"] == "https://www.immobilienscout24.de/expose/173558850"
    assert l["image"].startswith("https://pictures.immobilienscout24.de/listings/")
    assert l["source"] == "immoscout24"
    assert l["search_name"] == "I"


def test_private_flag_in_description():
    listings, *_ = immoscout24.parse(DATA, {**ALL, "exclude_keywords": []})
    assert next(x for x in listings if x["id"] == "immoscout24-173556606")["description"].endswith("· privat")


def test_default_exclusions_and_nachmieter_kept():
    ids = {l["id"] for l in immoscout24.parse(DATA, ALL)[0]}
    assert "immoscout24-171381711" not in ids    # "voll möbliert"
    assert "immoscout24-173530563" not in ids    # Zwischenmiete
    assert "immoscout24-173556606" not in ids    # "WG Zimmer"
    assert "immoscout24-173536454" in ids        # "Nachmieter gesucht - Familienwohnung …"
    assert "nachmiete" not in immoscout24.DEFAULT_EXCLUDE_KEYWORDS_IS24


def test_area_filter_with_default_plz():
    from collector.config import DEFAULT_TARGET_PLZ
    listings, raw, ok = immoscout24.parse(DATA, {"name": "I", "plz": DEFAULT_TARGET_PLZ, "min_rooms": 3})
    assert ok and raw == 100
    assert "immoscout24-173558850" in {l["id"] for l in listings}
    assert all(re.search(r"\b(\d{5})\b", l["location"]).group(1) in DEFAULT_TARGET_PLZ for l in listings)


def test_half_rooms_parsed():
    ids = {l["id"] for l in immoscout24.parse(
        DATA, {**ALL, "exclude_keywords": [], "min_rooms": 3.5, "max_rooms": 3.5})[0]}
    assert "immoscout24-173558756" in ids


def test_entry_without_street_is_readable_but_plz_filtered():
    base = {"exclude_keywords": []}
    listings, raw, ok = immoscout24.parse(DATA, {"name": "I", "plz": ["12049"], **base})
    assert ok and raw == 100 and "immoscout24-173558766" in {l["id"] for l in listings}
    listings, raw, ok = immoscout24.parse(DATA, {"name": "I", "plz": ["10437"], **base})
    assert ok and raw == 100 and "immoscout24-173558766" not in {l["id"] for l in listings}


def test_not_json_is_not_ok(caplog):
    with caplog.at_level(logging.WARNING):
        assert immoscout24.parse("<html>nope</html>", ALL) == ([], 0, False)
    assert "App-Kennung" in caplog.text


def test_items_missing_is_not_ok():
    assert immoscout24.parse('{"totalResults": 3}', ALL)[2] is False


def test_total_without_items_is_not_ok():
    assert immoscout24.parse('{"totalResults": 5, "resultListItems": []}', ALL)[2] is False


@pytest.mark.parametrize("text", ['{"totalResults": 0, "resultListItems": []}', '{"resultListItems": []}'])
def test_empty_result_is_not_ok(text, caplog):
    with caplog.at_level(logging.WARNING):
        assert immoscout24.parse(text, ALL) == ([], 0, False)
    assert "WARNING" in [r.levelname for r in caplog.records][0]


def test_no_postcode_in_any_entry_is_not_ok(caplog):
    text = ('{"totalResults": 2, "resultListItems": [{"type": "EXPOSE_RESULT", "item": {"id": "1"}}, '
            '{"type": "EXPOSE_RESULT", "item": {"id": "2", "address": {"line": "Berlin"}}}]}')
    with caplog.at_level(logging.WARNING):
        listings, raw, ok = immoscout24.parse(text, ALL)
    assert raw == 2 and ok is False
    assert "PLZ" in caplog.text


def test_fetch_decodes_body_as_utf8(monkeypatch):
    mojibake = DATA.encode("utf-8").decode("latin-1")
    capture_post(monkeypatch, immoscout24, text=mojibake, content=DATA.encode("utf-8"))
    r = immoscout24.fetch({"name": "I", "plz": [], "exclude_keywords": []})
    assert r.outcome == "ok" and any("ü" in l["title"] + l["location"] for l in r.listings)


def test_all_unreadable_is_not_ok(caplog):
    text = '{"totalResults": 2, "resultListItems": [{"type": "EXPOSE_RESULT", "item": {}}, {"type": "EXPOSE_RESULT", "item": {"title": "x"}}]}'
    with caplog.at_level(logging.WARNING):
        listings, raw, ok = immoscout24.parse(text, ALL)
    assert (listings, raw, ok) == ([], 0, False)
    assert "2" in caplog.text and "nicht lesbar" in caplog.text


def test_some_unreadable_warns_but_ok(caplog):
    text = ('{"totalResults": 2, "resultListItems": [{"type": "EXPOSE_RESULT", "item": {}}, '
            '{"type": "EXPOSE_RESULT", "item": {"id": "5", "address": {"line": "10115 Berlin"}}}]}')
    with caplog.at_level(logging.WARNING):
        listings, raw, ok = immoscout24.parse(text, ALL)
    assert ok and raw == 1 and listings[0]["title"] == "–"
    assert "1 Einträge nicht lesbar" in caplog.text


def test_fetch_sends_one_post(monkeypatch):
    seen = capture_post(monkeypatch, immoscout24, text=DATA)
    r = immoscout24.fetch({"name": "I", "plz": [], "min_rooms": 3, "max_rooms": 4})
    assert r.outcome == "ok" and r.raw_count == 100 and seen["calls"] == 1
    url = seen["url"]
    assert url.startswith("https://api.mobile.immobilienscout24.de/search/list?")
    assert "numberofrooms=3.0-4.0" in url and "sorting=-firstactivation" in url and "pagesize=100" in url
    assert "geocodes=%2Fde%2Fberlin%2Fberlin" in url
    assert seen["headers"]["User-Agent"] == "ImmoScout_28.9_27.2_._"
    assert "Accept-Encoding" not in seen["headers"]
    assert seen["json"] == {"supportedResultListType": [], "userData": {}}
    assert seen["timeout"] == 30


@pytest.mark.parametrize("search,expected", [
    ({"min_rooms": 3}, "numberofrooms=3.0-&"),
    ({"max_rooms": 4}, "numberofrooms=-4.0&"),
])
def test_fetch_one_sided_rooms(monkeypatch, search, expected):
    seen = capture_post(monkeypatch, immoscout24, text=DATA)
    immoscout24.fetch({"name": "I", "plz": [], **search})
    assert expected in seen["url"]


def test_fetch_without_rooms_omits_parameter(monkeypatch):
    seen = capture_post(monkeypatch, immoscout24, text=DATA)
    immoscout24.fetch({"name": "I", "plz": []})
    assert "numberofrooms" not in seen["url"]


def test_fetch_http_429_fails(monkeypatch):
    capture_post(monkeypatch, immoscout24, status=429)
    r = immoscout24.fetch({"name": "I", "plz": []})
    assert r.outcome == "error" and r.http_status == 429 and r.error == "HTTP 429"


def test_fetch_not_json_is_suspect(monkeypatch):
    capture_post(monkeypatch, immoscout24, text="<html>")
    r = immoscout24.fetch({"name": "I", "plz": []})
    assert r.outcome == "suspect"


def test_fetch_network_error_never_raises(monkeypatch):
    monkeypatch.setattr(immoscout24.requests, "post", raises(requests.ConnectionError("down")))
    r = immoscout24.fetch({"name": "I", "plz": []})
    assert r.outcome == "error" and "ConnectionError" in r.error


@pytest.mark.parametrize("status,text,expected", [
    (200, '{"header": {"id": "1"}}', "alive"), (404, '{"error": "x"}', "gone"),
    (429, "", "unknown"), (500, "", "unknown"), (200, "<html>", "unknown")])
def test_check_alive(monkeypatch, status, text, expected):
    json_data = json.loads(text) if text.startswith("{") else None
    seen = capture_get(monkeypatch, immoscout24, status=status, text=text, json_data=json_data)
    assert immoscout24.check_alive({"id": "immoscout24-173558850", "source": "immoscout24"}) == expected
    assert seen["url"] == "https://api.mobile.immobilienscout24.de/expose/173558850"
    assert seen["headers"]["User-Agent"] == "ImmoScout_27.3_26.0_._"
    assert seen["calls"] == 1


def test_check_alive_network_error_is_unknown(monkeypatch):
    monkeypatch.setattr(immoscout24.requests, "get", raises(requests.ConnectionError("down")))
    assert immoscout24.check_alive({"id": "immoscout24-1"}) == "unknown"


def test_other_entry_types_are_skipped_silently(caplog):
    text = ('{"totalResults": 3, "resultListItems": [{"type": "AD_BANNER"}, {"type": "PROMO", "item": {}}, '
            '{"type": "EXPOSE_RESULT", "item": {"id": "5", "address": {"line": "10115 Berlin"}}}]}')
    with caplog.at_level(logging.WARNING):
        listings, raw, ok = immoscout24.parse(text, ALL)
    assert ok and raw == 1 and len(listings) == 1
    assert "nicht lesbar" not in caplog.text


def test_only_other_entry_types_is_not_ok():
    text = '{"totalResults": 2, "resultListItems": [{"type": "AD_BANNER"}, {"type": "PROMO"}]}'
    assert immoscout24.parse(text, ALL) == ([], 0, False)
