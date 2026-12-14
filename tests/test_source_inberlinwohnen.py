# Aufgenommen 2026-12-14 von https://www.inberlinwohnen.de/wohnungsfinder/ (Seite 1), Wohnungs-IDs: 25538, 25537, 25536, 25535, 25534, 25533, 25532, 25528, 25527, 25526
import html, json
from pathlib import Path
from collector.sources import SOURCES, inberlinwohnen as ibw

FIX = Path(__file__).parent / "fixtures"
REAL = (FIX / "inberlinwohnen_page1.html").read_text(encoding="utf-8")
SEARCH = {"name": "L"}
KEYS = {"id", "source", "title", "price", "location", "description", "url", "image", "search_name"}

def wrap(v):
    """Livewire-Verpackung: Listen/Objekte als [wert, {"s": "arr"}]."""
    if isinstance(v, dict):
        return [{k: wrap(x) for k, x in v.items()}, {"s": "arr"}]
    if isinstance(v, list):
        return [[wrap(x) for x in v], {"s": "arr"}]
    return v

def snap(data):
    payload = {"data": {k: wrap(v) for k, v in data.items()}, "memo": {"id": "x"}}
    return f'<div wire:snapshot="{html.escape(json.dumps(payload, ensure_ascii=False))}"></div>'

def item(id=1, **over):
    base = {"id": id, "objectId": f"O/{id}", "title": f"Wohnung {id}",
            "deeplink": f"https://www.degewo.de/de/properties/W{id}.html",
            "rooms": "3,0", "area": "84,39", "rentNet": "1.221,97", "extraCosts": "243,20",
            "rentGross": 1465.17, "occupationDate": "01.02.2027",
            "imagePath": f"images/apartments/{id}.webp",
            "address": {"street": "Knyphausenweg", "number": "8", "zipCode": "12349", "district": "Pankow"},
            "company": {"name": "degewo "},
            "details": [[{"label": "WBS", "value": "nicht erforderlich"}]]}
    base.update(over)
    return base

def page(item_ids, items, per_page=10):
    return ("<html><body>" + snap({"itemIds": item_ids, "itemsPerPage": per_page})
            + "".join(snap({"item": i}) for i in items) + "</body></html>")


def test_registry_and_constants():
    assert SOURCES["inberlinwohnen"] is ibw
    assert ibw.NAME == "inberlinwohnen" and ibw.INVENTORY_MODE == "complete"
    assert not hasattr(ibw, "check_alive")

def test_real_page_is_read_completely():
    p = ibw.parse_page(REAL, SEARCH)
    assert p.raw_count == 10 and p.readable == 10 and len(p.listings) == 10
    assert p.per_page == 10 and len(p.item_ids) > 100 and ibw.page_ok(p, 1)
    for l in p.listings:
        assert set(l) == KEYS and l["source"] == "inberlinwohnen" and l["search_name"] == "L"
        assert l["id"].startswith("inberlinwohnen-") and l["url"].startswith("https://")
        assert l["title"] and l["location"] and l["price"]
    assert {int(l["id"].split("-")[1]) for l in p.listings} <= set(p.item_ids)

def test_parse_returns_the_common_triple():
    listings, raw, ok = ibw.parse(REAL, SEARCH)
    assert ok and raw == 10 and len(listings) == 10

def test_field_mapping():
    (l,) = ibw.parse_page(page([7], [item(7)]), SEARCH).listings
    assert l["id"] == "inberlinwohnen-7" and l["title"] == "Wohnung 7"
    assert l["price"] == "1.465,17 € warm"
    assert l["location"] == "Pankow – Knyphausenweg 8, 12349"
    assert l["url"] == "https://www.degewo.de/de/properties/W7.html"
    assert l["image"] == "https://www.inberlinwohnen.de/img/images/apartments/7.webp"
    for part in ("degewo", "3,0", "84,39", "1.221,97", "243,20", "nicht erforderlich", "01.02.2027"):
        assert part in l["description"]

def test_price_falls_back_to_cold_rent_and_missing_image_is_empty():
    (l,) = ibw.parse_page(page([1], [item(1, rentGross=None, imagePath=None)]), SEARCH).listings
    assert l["price"] == "1.221,97 € kalt" and l["image"] == ""

def test_item_as_one_element_list_is_read():                     # Review Focus 2
    text = "<html>" + snap({"itemIds": [1], "itemsPerPage": 10}) + snap({"item": [item(1)]}) + "</html>"
    assert len(ibw.parse_page(text, SEARCH).listings) == 1

def test_entities_and_encoded_links_survive():                   # Review Focus 3
    it = item(1, title='Hell & "ruhig" – Schöneberg',
              deeplink="https://stadtundland.de/wohnungssuche/1001%2F6562%2F00083?a=1&b=2")
    (l,) = ibw.parse_page(page([1], [it]), SEARCH).listings
    assert l["title"] == 'Hell & "ruhig" – Schöneberg'
    assert l["url"] == "https://stadtundland.de/wohnungssuche/1001%2F6562%2F00083?a=1&b=2"

def ids(search, *items):
    return [l["id"] for l in ibw.parse_page(page([i["id"] for i in items], list(items)), {"name": "L", **search}).listings]

def test_filter_bezirke_ignores_case_and_whitespace():           # Review Focus 4
    a = item(1, address={"district": "Pankow "}); b = item(2, address={"district": "Spandau"})
    assert ids({"bezirke": ["pankow"]}, a, b) == ["inberlinwohnen-1"]
    assert len(ids({"bezirke": []}, a, b)) == 2 and len(ids({}, a, b)) == 2

def test_filter_rooms_range_with_comma_numbers():                # Review Focus 4
    items = [item(1, rooms="2,5"), item(2, rooms="3,0"), item(3, rooms=4), item(4, rooms="5,0")]
    assert ids({"zimmer_von": 3, "zimmer_bis": 4}, *items) == ["inberlinwohnen-2", "inberlinwohnen-3"]
    assert ids({"zimmer_von": 3}, *items) == ["inberlinwohnen-2", "inberlinwohnen-3", "inberlinwohnen-4"]

def test_filter_wbs():
    yes = item(1, details=[[{"label": "WBS", "value": "erforderlich"}]]); no = item(2)
    assert ids({"wbs": "nein"}, yes, no) == ["inberlinwohnen-2"]
    assert ids({"wbs": "ja"}, yes, no) == ["inberlinwohnen-1"]
    assert len(ids({}, yes, no)) == 2

def test_filter_max_total_rent_reads_number_or_german_text():    # Review Focus 4
    items = [item(1, rentGross=1465.17), item(2, rentGross="1.221,97"), item(3, rentGross=900)]
    assert ids({"gesamtmiete_bis": 1300}, *items) == ["inberlinwohnen-2", "inberlinwohnen-3"]

def test_unreadable_filter_field_keeps_the_listing():            # Review Focus 4
    items = [item(1, rooms="unbekannt"), item(2, rooms=None), item(3, rentGross=None),
             item(4, address=None), item(5, details=None)]
    assert ids({"zimmer_von": 3}, items[0], items[1]) == ["inberlinwohnen-1", "inberlinwohnen-2"]
    assert ids({"gesamtmiete_bis": 100}, items[2]) == ["inberlinwohnen-3"]
    assert ids({"bezirke": ["Mitte"]}, items[3]) == ["inberlinwohnen-4"]
    assert ids({"wbs": "nein"}, items[4]) == ["inberlinwohnen-5"]

def test_exclude_keywords_use_the_shared_filter():
    a = item(1, title="Möbliertes Apartment"); b = item(2)
    assert ids({"exclude_keywords": ["möbliert"]}, a, b) == ["inberlinwohnen-2"]
    assert len(ids({}, a, b)) == 2                               # Standard: keine Ausschlüsse

def test_unreadable_flat_is_skipped_but_counted(caplog):
    p = ibw.parse_page(page([1, 2], [item(1), item(2, deeplink=None)]), SEARCH)
    assert p.raw_count == 2 and p.readable == 1 and len(p.listings) == 1
    assert ibw.page_ok(p, 1) and "WARNING" in caplog.text

def test_non_http_deeplink_makes_the_flat_unreadable(caplog):
    p = ibw.parse_page(page([1, 2], [item(1), item(2, deeplink="javascript:alert(1)")]), SEARCH)
    assert p.raw_count == 2 and p.readable == 1 and [l["id"] for l in p.listings] == ["inberlinwohnen-1"]
    assert ibw.page_ok(p, 1) and "WARNING" in caplog.text

def test_page_ok_cases():
    assert ibw.page_ok(ibw.parse_page(page([], []), SEARCH), 1)                       # leerer Bestand
    assert not ibw.page_ok(ibw.parse_page((FIX / "inberlinwohnen_no_livewire.html").read_text(), SEARCH), 1)
    assert not ibw.page_ok(ibw.parse_page("", SEARCH), 1)
    assert not ibw.page_ok(ibw.parse_page(page(list(range(1, 26)), [item(i) for i in range(1, 8)]), SEARCH), 1)   # 7 statt 10
    short = ibw.parse_page(page(list(range(1, 26)), [item(i) for i in range(21, 26)]), SEARCH)
    assert ibw.page_ok(short, 3) and not ibw.page_ok(short, 2)                        # letzte Seite: 5 erwartet
    broken = ibw.parse_page(page([1, 2], [item(None), item(2, deeplink="")]), SEARCH)
    assert broken.raw_count == 2 and broken.readable == 0 and not ibw.page_ok(broken, 1)
    assert ibw.page_ok(short, 3, total=25, per_page=10) and not ibw.page_ok(short, 3, total=40, per_page=10)

def test_parse_page_never_raises_on_garbage_snapshots():
    text = '<div wire:snapshot="kein json"></div><div wire:snapshot="{&quot;data&quot;: 5}"></div>' + page([1], [item(1)])
    assert len(ibw.parse_page(text, SEARCH).listings) == 1


def test_number_reads_german_and_dot_decimal_text():
    n = ibw._number
    assert n("1.221,97") == 1221.97 and n("2,5") == 2.5 and n("1.221") == 1221.0
    assert n("3.5") == 3.5 and n("1465.17") == 1465.17 and n(4) == 4.0
    assert n("nan") is None and n("inf") is None and n("-inf") is None
    assert n(float("nan")) is None and n("abc") is None and n(True) is None


def test_dot_decimal_strings_filter_correctly():
    items = [item(1, rooms="3.5"), item(2, rooms="2.5")]
    assert ids({"zimmer_von": 3, "zimmer_bis": 4}, *items) == ["inberlinwohnen-1"]
    assert ids({"gesamtmiete_bis": 1500}, item(3, rentGross="1465.17")) == ["inberlinwohnen-3"]
    assert ids({"gesamtmiete_bis": 1400}, item(3, rentGross="1465.17")) == []


def test_non_finite_numbers_count_as_unreadable():
    (l,) = ibw.parse_page(page([1], [item(1, rentGross="inf")]), SEARCH).listings
    assert l["price"] == "1.221,97 € kalt"
    assert ids({"gesamtmiete_bis": 100}, item(2, rentGross="nan")) == ["inberlinwohnen-2"]
    assert ids({"zimmer_von": 3}, item(3, rooms="inf")) == ["inberlinwohnen-3"]


def test_unreadable_flat_warning_names_the_flat(caplog):
    ibw.parse_page(page([1], [item(None, title="Titel X", deeplink=None)]), SEARCH)
    assert "Titel X" in caplog.text
