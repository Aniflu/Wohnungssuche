import re
from pathlib import Path

import requests

from collector.sources import adler
from conftest import capture_get, raises

FIXTURES = Path(__file__).parent / "fixtures"
HTML = (FIXTURES / "adler_results.html").read_text(encoding="utf-8")


def test_parses_all_cards_and_filters_by_area():
    listings, present, raw, ok = adler.parse_page(HTML, {"name": "A", "plz": ["13125"], "min_rooms": 3})
    assert ok and raw == 13 and len(present) == 13
    assert [l["id"] for l in listings] == ["adler-639", "adler-775", "adler-823"]
    l = listings[0]
    assert l["source"] == "adler" and l["search_name"] == "A"
    assert l["price"] == "2.283 €"
    assert l["location"] == "Röbellweg 4/6, 13125 Berlin"
    assert l["description"] == "4 Zimmer, 129,54 m²"
    assert l["url"].startswith("https://www.adler-group.com/expose?")
    assert "&amp;" not in l["url"]
    assert l["image"].startswith("https://resources.everreal.co/")


def test_one_room_cards_without_word_zimmer():
    listings, *_ = adler.parse_page(HTML, {"name": "A", "max_rooms": 1})
    assert {l["id"] for l in listings} == {"adler-1033", "adler-1039"}


def test_page_without_counter_and_cards_is_not_ok():
    assert adler.parse_page("<html><body>Wartung</body></html>", {"name": "A"})[3] is False


def test_counter_zero_without_cards_is_ok():
    html = '<h1><span class="object-found-count">0</span> Ergebnisse</h1>'
    assert adler.parse_page(html, {"name": "A"}) == ([], set(), 0, True)


def test_cards_present_but_unreadable_is_not_ok(caplog):
    html = ('<span class="object-found-count">2</span>'
            '<div class="single-object" data-object-id="1"><h3>x</h3></div>'
            '<div class="single-object" data-object-id="2"><h3>y</h3></div>')
    with caplog.at_level("WARNING"):
        assert adler.parse_page(html, {"name": "A"})[3] is False
    assert any(r.levelname == "WARNING" and "2" in r.getMessage() for r in caplog.records)


def test_counter_above_cards_on_page_is_not_ok():
    # Mehr Treffer gemeldet als Karten auf der Seite (Blätterung nicht unterstützt):
    # Bestand unvollständig, darf nicht als vollständig gelten.
    html = HTML.replace('object-found-count">13<', 'object-found-count">14<')
    assert adler.parse_page(html, {"name": "A"})[3] is False


def test_fetch_ok_sets_present_ids(monkeypatch):
    seen = capture_get(monkeypatch, adler, text=HTML)
    r = adler.fetch({"name": "A", "plz": ["13125"], "min_rooms": 3})
    assert r.outcome == "ok" and r.raw_count == 13
    assert len(r.present_ids) == 13 and "adler-639" in r.present_ids
    assert [l["id"] for l in r.listings] == ["adler-639", "adler-775", "adler-823"]
    assert seen["url"] == adler.SEARCH_URL
    assert "Accept-Encoding" not in seen["headers"]
    # Adler antwortet zeitweise erst nach >20 s (gemessen 2026-12-14)
    assert seen["kwargs"]["timeout"] == 45


def test_fetch_http_500_fails(monkeypatch):
    capture_get(monkeypatch, adler, status=500)
    r = adler.fetch({"name": "A"})
    assert r.outcome == "error" and r.http_status == 500 and r.error == "HTTP 500"


def test_fetch_network_error_never_raises(monkeypatch):
    monkeypatch.setattr(adler.requests, "get", raises(requests.ConnectionError("weg")))
    r = adler.fetch({"name": "A"})
    assert r.outcome == "error" and r.error == "ConnectionError: weg"


def test_unreadable_card_with_known_id_stays_present():
    html = ('<span class="object-found-count">1</span>'
            '<div class="single-object" data-object-id="42"><h3>x</h3></div>')
    _l, present, raw_count, page_ok = adler.parse_page(html, {"name": "A"})
    assert present == {"adler-42"}


def test_counter_compared_to_present_not_cards():
    # Eine Karte ohne ID: 13 Karten, Zähler 13, aber nur 12 bekannte IDs
    html = re.sub(r' data-object-id="[^"]*"', "", HTML, count=1)
    assert adler.parse_page(html, {"name": "A"})[3] is False


def test_absolute_href_is_not_prefixed_twice():
    html = HTML.replace('<a href="/expose?', '<a href="https://www.adler-group.com/expose?', 1)
    listings, _, _, ok = adler.parse_page(html, {"name": "A", "plz": ["13125"], "min_rooms": 3})
    assert ok and listings[0]["url"].startswith("https://www.adler-group.com/expose?")
    assert listings[0]["url"].count("https://") == 1


def test_duplicate_object_id_yields_one_listing():
    card = re.search(r'<div class="col-12 col-md-6 single-object[^>]*data-object-id="639".*?(?=<div class="col-12 col-md-6 single-object)', HTML, re.S)
    assert card, "Karte 639 nicht gefunden"
    html = HTML.replace(card.group(0), card.group(0) * 2, 1)
    listings, present, raw, _ = adler.parse_page(html, {"name": "A", "plz": ["13125"], "min_rooms": 3})
    assert [l["id"] for l in listings].count("adler-639") == 1
    assert raw == 13 and len(present) == 13
