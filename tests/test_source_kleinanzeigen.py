# Fixtures aufgenommen am 2026-12-14 (kleinanzeigen.de, Suche Berlin 10437, 3-5 Zimmer):
# kleinanzeigen_results.html = 6 Karten (eine doppelt wie bei TOP-Anzeigen), ohne Skripte/Styles;
# kleinanzeigen_detail_alive.html = Detailseite reduziert auf die pageType-Zeile.
import re
from pathlib import Path

import pytest
import requests
from conftest import FakeResponse, capture_get, raises, returns

from collector.sources import SOURCES, base, kleinanzeigen

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE = (FIXTURES / "kleinanzeigen_results.html").read_text(encoding="utf-8")
DETAIL_ALIVE = (FIXTURES / "kleinanzeigen_detail_alive.html").read_text(encoding="utf-8")
SEARCH = {"name": "S", "location_id": "3491", "postal_code": "10437", "min_rooms": 3, "max_rooms": 5,
          "exclude_keywords": [], "exclude_title_keywords": []}
FIRST_TITLE = "Stilvoll sanierter Altbau"


def test_registry_and_constants():
    assert SOURCES["kleinanzeigen"] is kleinanzeigen
    assert kleinanzeigen.NAME == "kleinanzeigen" and kleinanzeigen.INVENTORY_MODE == "partial"


def test_fetch_result_outcome():
    assert base.FetchResult([], 0, 200, True).outcome == "ok"
    assert base.FetchResult([], 0, 200, False).outcome == "suspect"
    assert base.FetchResult([], 5, 403, True).outcome == "suspect"
    assert base.FetchResult([], 5, 200, True, error="x").outcome == "error"
    r = base.FetchResult.failed("HTTP 503", http_status=503)
    assert r.outcome == "error" and r.http_status == 503 and r.listings == [] and r.raw_count == 0 and not r.page_ok
    assert base.FetchResult.failed("boom").http_status is None


def test_build_url_formats_and_missing_location():
    assert kleinanzeigen.build_url({**SEARCH, "no_swap": True}) == (
        "https://www.kleinanzeigen.de/s-wohnung-mieten/10437/"
        "c203l3491r5+wohnung_mieten.zimmer_d:3%2C5+wohnung_mieten.swap_s:nein")
    assert kleinanzeigen.build_url({"city_id": "k0", "min_rooms": 2, "max_rooms": 3, "min_price": 500}) == (
        "https://www.kleinanzeigen.de/s-wohnung-mieten/k0/anzeige:angebote/preis:500:/zimmer:2:3")
    with pytest.raises(ValueError, match="location_id oder city_id"):
        kleinanzeigen.build_url({"name": "x"})


def test_parse_reads_all_fields_from_current_layout():
    listings, raw, ok = kleinanzeigen.parse(FIXTURE, SEARCH)
    assert ok and raw == 5 and len(listings) == 5            # 6 articles, one duplicate
    for l in listings:
        assert set(l) == {"id", "source", "title", "price", "location", "description", "url", "image", "search_name"}
        assert l["id"].startswith("kleinanzeigen-") and l["source"] == "kleinanzeigen"
        assert l["title"] and l["url"].startswith("https://www.kleinanzeigen.de/s-anzeige/")
        assert re.fullmatch(r"[\d.,]+\s*€(\s*VB)?", l["price"]) and re.match(r"\d{5} ", l["location"])
        assert l["search_name"] == "S"


def test_raw_count_is_before_filters_and_distance_filter_applies():
    listings, raw, ok = kleinanzeigen.parse(FIXTURE, {**SEARCH, "max_distance_km": 0})
    assert listings == [] and raw == 5 and ok
    listings, raw, _ = kleinanzeigen.parse(FIXTURE, {**SEARCH, "max_distance_km": 5})
    assert len(listings) == 5


def test_garbage_and_foreign_pages_are_not_page_ok():
    assert kleinanzeigen.parse("\x8b\x1f\x00garbage", SEARCH) == ([], 0, False)
    assert kleinanzeigen.parse("<html><body><h1>Zugriff verweigert</h1></body></html>", SEARCH) == ([], 0, False)


def test_default_keyword_filter_still_applies():
    s = {k: v for k, v in SEARCH.items() if not k.startswith("exclude")}
    assert FIRST_TITLE in FIXTURE
    html = FIXTURE.replace(FIRST_TITLE, "Zwischenmiete 3 Zimmer")
    listings, raw, _ = kleinanzeigen.parse(html, s)
    assert raw == 5 and len(listings) < 5


def test_fetch_never_raises(monkeypatch):
    assert kleinanzeigen.fetch({"name": "ohne Ort"}).outcome == "error"
    monkeypatch.setattr(kleinanzeigen.requests, "get", raises(requests.ConnectionError("x")))
    assert kleinanzeigen.fetch(SEARCH).outcome == "error"
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=200, text="<html></html>"))
    r = kleinanzeigen.fetch(SEARCH)
    assert r.outcome == "suspect" and r.http_status == 200
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=503, text=""))
    r = kleinanzeigen.fetch(SEARCH)
    assert r.outcome == "error" and r.http_status == 503 and r.error == "HTTP 503"


def test_fetch_ok_returns_listings(monkeypatch):
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=200, text=FIXTURE))
    r = kleinanzeigen.fetch(SEARCH)
    assert r.outcome == "ok" and r.raw_count == 5 and len(r.listings) == 5 and r.error is None


def test_fetch_sends_no_accept_encoding_and_no_session(monkeypatch):
    seen = capture_get(monkeypatch, kleinanzeigen, text=FIXTURE)
    monkeypatch.setattr(requests, "Session", raises(AssertionError("Session verboten")))
    kleinanzeigen.fetch(SEARCH)
    assert seen["calls"] == 1
    assert "Accept-Encoding" not in seen["headers"]
    assert seen["url"] == kleinanzeigen.build_url(SEARCH)


def test_check_alive(monkeypatch):
    url = {"url": "https://www.kleinanzeigen.de/s-anzeige/x/1-203-1"}
    redirected = [FakeResponse(status=301)]
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=200, text=DETAIL_ALIVE))
    assert kleinanzeigen.check_alive(url) == "alive"
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=404))
    assert kleinanzeigen.check_alive(url) == "gone"
    monkeypatch.setattr(kleinanzeigen.requests, "get",
                        returns(status=200, text="<html>Startseite</html>", history=redirected))
    assert kleinanzeigen.check_alive(url) == "gone"
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=500))
    assert kleinanzeigen.check_alive(url) == "unknown"
    monkeypatch.setattr(kleinanzeigen.requests, "get", raises(requests.ConnectionError("x")))
    assert kleinanzeigen.check_alive(url) == "unknown"
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=200, text="<html>kein Marker</html>"))
    assert kleinanzeigen.check_alive(url) == "unknown"
    monkeypatch.setattr(kleinanzeigen.requests, "get",
                        returns(status=200, text=DETAIL_ALIVE, history=redirected))
    assert kleinanzeigen.check_alive(url) == "unknown"
