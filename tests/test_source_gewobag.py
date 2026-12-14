# Fixtures aufgenommen am 2026-12-14 (gewobag.de, Suche zimmer_von=3 ohne Bezirksfilter, da die
# Standardsuche mit Bezirken nur 1 Treffer hatte; leere Seite: zimmer_von=9):
# Jeweils nur das Formular form.rental-form plus bis zu 3 article.gw-offer, ohne Skripte/Styles.
import logging
from pathlib import Path

import pytest
import requests
from conftest import FakeResponse, capture_get, raises

from collector.sources import SOURCES, base, gewobag

FIXTURES = Path(__file__).parent / "fixtures"
RESULTS = (FIXTURES / "gewobag_results.html").read_text(encoding="utf-8")
EMPTY = (FIXTURES / "gewobag_empty.html").read_text(encoding="utf-8")
SEARCH = {"name": "G", "zimmer_von": 3}
NEXT_LINK = '<a class="next page-numbers" href="https://www.gewobag.de/page2/">weiter</a>'
KEYS = {"id", "source", "title", "price", "location", "description", "url", "image", "search_name"}


def test_registry_and_constants():
    assert SOURCES["gewobag"] is gewobag
    assert gewobag.NAME == "gewobag" and gewobag.INVENTORY_MODE == "complete"
    assert gewobag.PAGE_MARKER == "form.rental-form" and gewobag.MAX_PAGES == 10


def test_build_url():
    url = gewobag.build_url({"bezirke": ["pankow"], "zimmer_von": 3, "gesamtmiete_bis": ""})
    assert url == (
        "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/wohnung/"
        "?objekttyp%5B%5D=wohnung&bezirke_filter%5B%5D=pankow&zimmer_von=3")


def test_parse_reads_fields():
    listings, raw, ok = gewobag.parse(RESULTS, SEARCH)
    assert ok and raw == len(listings) == 3
    for l in listings:
        assert set(l) == KEYS
        assert l["id"].startswith("gewobag-") and l["source"] == "gewobag"
        assert l["title"] and l["url"].startswith("https://www.gewobag.de/") and l["location"]
        assert l["search_name"] == "G"
    assert len({l["id"] for l in listings}) == 3


def test_empty_result_page_is_ok_with_zero_listings():
    assert gewobag.parse(EMPTY, SEARCH) == ([], 0, True)


def test_foreign_page_and_garbage_are_not_ok():
    assert gewobag.parse("<html><body><h1>Startseite</h1></body></html>", SEARCH) == ([], 0, False)
    assert gewobag.parse("\x00\x1f� binary garbage", SEARCH) == ([], 0, False)
    assert gewobag.parse("", SEARCH) == ([], 0, False)


def test_exclude_keywords_reduce_kept_but_not_raw():
    first = gewobag.parse(RESULTS, SEARCH)[0][0]
    kw = first["title"].lower()
    listings, raw, ok = gewobag.parse(RESULTS, {**SEARCH, "exclude_keywords": [kw.upper()]})
    assert ok and raw == 3 and len(listings) < 3
    assert first["id"] not in {l["id"] for l in listings}
    listings, raw, _ = gewobag.parse(RESULTS, {**SEARCH, "exclude_keywords": ["gibtsnicht-xyz"]})
    assert raw == 3 and len(listings) == 3


def _pager(monkeypatch, pages):
    """Liefert die Seiten der Reihe nach (Exception-Instanzen werden geworfen)."""
    calls, sleeps = [], []

    def fake_get(url, *a, **k):
        calls.append(url)
        item = pages[len(calls) - 1]
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(gewobag.requests, "get", fake_get)
    monkeypatch.setattr(gewobag.time, "sleep", sleeps.append)
    return calls, sleeps


def test_fetch_follows_pagination(monkeypatch):
    page2 = RESULTS.replace("mietangebote/", "mietangebote/p2-")
    calls, sleeps = _pager(monkeypatch, [
        FakeResponse(200, RESULTS.replace("</body>", NEXT_LINK + "</body>")),
        FakeResponse(200, page2),
    ])
    r = gewobag.fetch(SEARCH)
    assert r.outcome == "ok" and r.http_status == 200 and r.page_ok
    assert r.raw_count == len(r.listings) == 6 and len({l["id"] for l in r.listings}) == 6
    assert calls[1] == "https://www.gewobag.de/page2/" and len(calls) == 2
    assert sleeps == [2]


def test_fetch_stops_at_max_pages(monkeypatch):
    page = RESULTS.replace("</body>", NEXT_LINK + "</body>")
    calls, sleeps = _pager(monkeypatch, [FakeResponse(200, page)] * 20)
    r = gewobag.fetch(SEARCH)
    assert len(calls) == gewobag.MAX_PAGES and r.outcome == "suspect" and not r.page_ok
    assert len(sleeps) == gewobag.MAX_PAGES - 1


def test_max_pages_with_next_link_warns(monkeypatch, caplog):
    page = RESULTS.replace("</body>", NEXT_LINK + "</body>")
    _pager(monkeypatch, [FakeResponse(200, page)] * 20)
    with caplog.at_level(logging.WARNING):
        gewobag.fetch(SEARCH)
    assert "mehr als 10 Seiten" in caplog.text


def test_exactly_max_pages_without_next_link_is_ok(monkeypatch):
    page = RESULTS.replace("</body>", NEXT_LINK + "</body>")
    calls, sleeps = _pager(monkeypatch, [FakeResponse(200, page)] * 9 + [FakeResponse(200, RESULTS)])
    r = gewobag.fetch(SEARCH)
    assert len(calls) == 10 and r.outcome == "ok" and len(sleeps) == 9


def _break_cards(text, n):
    """Macht die ersten n Karten unlesbar (Link entfernt)."""
    return text.replace("read-more-link", "weg-link", n)


def test_cards_without_any_readable_one_is_not_ok(caplog):
    broken = RESULTS.replace("read-more-link", "weg-link")
    with caplog.at_level(logging.WARNING):
        listings, raw, ok = gewobag.parse(broken, SEARCH)
    assert (listings, raw, ok) == ([], 0, False)
    assert "3 Karten" in caplog.text and "nicht lesbar" in caplog.text


def test_some_unreadable_cards_warn_once_but_ok(caplog):
    broken = _break_cards(RESULTS, 1)
    with caplog.at_level(logging.WARNING):
        listings, raw, ok = gewobag.parse(broken, SEARCH)
    assert ok and raw == len(listings) == 2
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "1 Karten nicht lesbar" in warnings[0].getMessage()


def test_check_alive(monkeypatch):
    listing = {"url": "https://www.gewobag.de/x/"}
    seen = capture_get(monkeypatch, gewobag, 200, '<div class="angebot-image">')
    assert gewobag.check_alive(listing) == "alive"
    assert seen["calls"] == 1 and seen["url"] == listing["url"]
    assert seen["kwargs"]["timeout"] == 20 and seen["kwargs"]["headers"] == gewobag.HEADERS
    capture_get(monkeypatch, gewobag, 404, "")
    assert gewobag.check_alive(listing) == "gone"
    capture_get(monkeypatch, gewobag, 200, "<html>Wartung</html>")
    assert gewobag.check_alive(listing) == "unknown"
    capture_get(monkeypatch, gewobag, 500, '<div class="angebot-image">')
    assert gewobag.check_alive(listing) == "unknown"


def test_check_alive_exceptions_are_unknown(monkeypatch):
    monkeypatch.setattr(gewobag.requests, "get", raises(requests.ConnectionError("weg")))
    assert gewobag.check_alive({"url": "https://x/"}) == "unknown"
    monkeypatch.setattr(gewobag.requests, "get", raises(RuntimeError("kaputt")))
    assert gewobag.check_alive({"url": "https://x/"}) == "unknown"
    assert gewobag.check_alive({}) == "unknown"


def test_fetch_stops_on_empty_page(monkeypatch):
    empty_with_next = EMPTY.replace("</body>", NEXT_LINK + "</body>")
    calls, _ = _pager(monkeypatch, [FakeResponse(200, empty_with_next)])
    r = gewobag.fetch(SEARCH)
    assert len(calls) == 1 and r.outcome == "ok" and r.listings == [] and r.raw_count == 0


def test_failing_second_page_is_error_not_partial(monkeypatch):
    first = RESULTS.replace("</body>", NEXT_LINK + "</body>")
    _pager(monkeypatch, [FakeResponse(200, first), FakeResponse(503, "x")])
    r = gewobag.fetch(SEARCH)
    assert r.outcome == "error" and r.http_status == 503 and r.error == "HTTP 503"
    assert r.listings == [] and r.raw_count == 0 and not r.page_ok
    _pager(monkeypatch, [FakeResponse(200, first), requests.ConnectionError("weg")])
    r = gewobag.fetch(SEARCH)
    assert r.outcome == "error" and r.listings == [] and "weg" in r.error


def test_non_ok_second_page_makes_result_suspect(monkeypatch):
    first = RESULTS.replace("</body>", NEXT_LINK + "</body>")
    _pager(monkeypatch, [FakeResponse(200, first), FakeResponse(200, "<html>Wartung</html>")])
    r = gewobag.fetch(SEARCH)
    assert r.outcome == "suspect" and not r.page_ok and r.http_status == 200


def test_fetch_never_raises(monkeypatch):
    monkeypatch.setattr(gewobag.requests, "get", raises(RuntimeError("kaputt")))
    r = gewobag.fetch(SEARCH)
    assert r.outcome == "error" and "kaputt" in r.error and r.http_status is None
    monkeypatch.setattr(gewobag.requests, "get", lambda *a, **k: FakeResponse(403, ""))
    assert gewobag.fetch(SEARCH).outcome == "error"
    monkeypatch.setattr(gewobag.requests, "get", lambda *a, **k: FakeResponse(200, None))
    assert gewobag.fetch(SEARCH).outcome == "error"
