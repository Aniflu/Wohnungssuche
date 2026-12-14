from datetime import datetime, timedelta
from conftest import listing

T0 = datetime(2026, 12, 14, 12, 0)
DIRECT = "https://www.howoge.de/immobiliensuche/wohnungssuche/detail/1770-24031-134.html"
PORTAL = "https://www.howoge.de/wohnungen-gewerbe/wohnungssuche/detail/1770-24031-134.html?t=ibw"

def t(m): return T0 + timedelta(minutes=m)
def direct(**o): return listing(id="howoge-1", source="howoge", url=DIRECT, title="direkt", **o)
def portal(**o): return listing(id="inberlinwohnen-5", source="inberlinwohnen", url=PORTAL, title="portal", **o)

def test_two_sources_show_one_entry_preferring_the_direct_source(store):
    store.upsert_listings([portal()], t(0))
    store.upsert_listings([direct()], t(10))
    (item,) = store.visible_listings()
    assert item["id"] == "howoge-1" and item["title"] == "direkt"
    assert item["found_at"] == t(0).isoformat()          # ältester Fund der Gruppe

def test_net_portal_entry_stays_when_direct_row_is_gone(store):
    store.upsert_listings([direct()], t(0)); store.upsert_listings([portal()], t(1))
    store.mark_gone(["howoge-1"], t(5))
    (item,) = store.visible_listings()
    assert item["id"] == "inberlinwohnen-5"

def test_group_disappears_only_when_all_rows_are_gone(store):
    store.upsert_listings([direct()], t(0)); store.upsert_listings([portal()], t(1))
    store.mark_gone(["howoge-1", "inberlinwohnen-5"], t(5))
    assert store.visible_listings() == []

def test_seen_entry_is_not_new_again_when_second_source_reports_it(store):
    store.upsert_listings([direct()], t(0)); store.mark_all_seen(t(1))
    store.upsert_listings([portal()], t(2))
    (item,) = store.visible_listings()
    assert item["is_new"] is False

def test_hide_hides_the_whole_group_also_for_later_rows(store):
    store.upsert_listings([direct()], t(0))
    assert store.hide("howoge-1", t(1)) is True
    store.upsert_listings([portal()], t(2))              # zweite Quelle meldet später
    assert store.visible_listings() == []
    store.mark_gone(["howoge-1"], t(3))                  # versteckte Zeile weg: bleibt versteckt
    assert store.visible_listings() == []

def test_hide_via_portal_id_hides_direct_row_too(store):
    store.upsert_listings([direct()], t(0)); store.upsert_listings([portal()], t(1))
    store.hide("inberlinwohnen-5", t(2))
    assert store.visible_listings() == []

def test_unrelated_listings_are_not_grouped(store):
    store.upsert_listings([listing(id="1"), listing(id="2"),
                           listing(id="inberlinwohnen-7", source="inberlinwohnen",
                                   url="https://www.gesobau.de/?immo_ref=a"),
                           listing(id="inberlinwohnen-8", source="inberlinwohnen",
                                   url="https://www.gesobau.de/?immo_ref=b")], t(0))
    assert len(store.visible_listings()) == 4

def test_hide_unknown_id_returns_false(store):
    assert store.hide("gibt-es-nicht", t(0)) is False
