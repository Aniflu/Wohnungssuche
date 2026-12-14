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

# --- Neue Zeilen erben hidden/seen aus ihrer Gruppe ---

def _row(store, listing_id):
    with store._tx() as c:
        return dict(c.execute("SELECT * FROM listings WHERE id = ?",
                              (listing_id,)).fetchone())

def test_new_row_inherits_hidden_from_its_group(store):
    store.upsert_listings([direct()], t(0))
    store.hide("howoge-1", t(1))
    store.upsert_listings([portal()], t(2))
    assert _row(store, "inberlinwohnen-5")["hidden_at"] == _row(store, "howoge-1")["hidden_at"]
    assert _row(store, "inberlinwohnen-5")["hidden_at"] == t(1).isoformat()
    assert store.visible_listings() == []

def test_hidden_flat_stays_hidden_after_the_hidden_row_is_pruned(store):
    store.upsert_listings([direct()], t(0))
    store.hide("howoge-1", t(1))
    store.upsert_listings([portal()], t(2))
    store.mark_gone(["howoge-1"], t(3))
    store.prune(t(3) + timedelta(days=31))
    assert _row_exists(store, "howoge-1") is False
    assert store.visible_listings() == []

def _row_exists(store, listing_id):
    with store._tx() as c:
        return c.execute("SELECT 1 FROM listings WHERE id = ?",
                         (listing_id,)).fetchone() is not None

def test_new_row_inherits_seen(store):
    store.upsert_listings([direct()], t(0)); store.mark_all_seen(t(1))
    store.upsert_listings([portal()], t(2))
    assert _row(store, "inberlinwohnen-5")["seen_at"] == _row(store, "howoge-1")["seen_at"]
    assert _row(store, "inberlinwohnen-5")["seen_at"] is not None
    store.mark_gone(["howoge-1"], t(3))
    store.prune(t(3) + timedelta(days=31))
    (item,) = store.visible_listings()
    assert item["id"] == "inberlinwohnen-5" and item["is_new"] is False

def test_inherits_latest_value_of_several_rows_and_leaves_them_untouched(store):
    other = listing(id="howoge-2", source="howoge", url=DIRECT)
    third = listing(id="inberlinwohnen-9", source="inberlinwohnen", url=PORTAL)
    store.upsert_listings([direct(), other], t(0))
    with store._tx() as c:
        c.execute("UPDATE listings SET hidden_at=?, seen_at=? WHERE id='howoge-1'",
                  (t(5).isoformat(), t(6).isoformat()))
        c.execute("UPDATE listings SET hidden_at=?, seen_at=NULL WHERE id='howoge-2'",
                  (t(8).isoformat(),))
    store.upsert_listings([third], t(10))
    row = _row(store, "inberlinwohnen-9")
    assert row["hidden_at"] == t(8).isoformat()
    assert row["seen_at"] == t(6).isoformat()
    one, two = _row(store, "howoge-1"), _row(store, "howoge-2")
    assert (one["hidden_at"], one["seen_at"]) == (t(5).isoformat(), t(6).isoformat())
    assert (two["hidden_at"], two["seen_at"]) == (t(8).isoformat(), None)

def test_row_without_group_or_with_clean_group_inherits_nothing(store):
    store.upsert_listings([listing(id="1")], t(0))
    store.upsert_listings([direct()], t(1)); store.upsert_listings([portal()], t(2))
    for i in ("1", "howoge-1", "inberlinwohnen-5"):
        row = _row(store, i)
        assert row["hidden_at"] is None and row["seen_at"] is None

def test_existing_row_update_does_not_inherit(store):
    store.upsert_listings([direct()], t(0)); store.upsert_listings([portal()], t(1))
    with store._tx() as c:
        c.execute("UPDATE listings SET hidden_at=?, seen_at=? WHERE id='howoge-1'",
                  (t(2).isoformat(), t(2).isoformat()))
    store.upsert_listings([portal()], t(3))
    row = _row(store, "inberlinwohnen-5")
    assert row["hidden_at"] is None and row["seen_at"] is None
