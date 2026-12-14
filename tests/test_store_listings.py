from datetime import datetime, timedelta

from collector.store import Store
from conftest import listing

T0 = datetime(2026, 12, 14, 10)
T1 = T0 + timedelta(minutes=5)
T2 = T1 + timedelta(minutes=5)
T3 = T2 + timedelta(minutes=5)


def test_new_listing_is_new_and_visible(store):
    assert store.upsert_listings([listing()], T0) == 1
    (row,) = store.visible_listings()
    assert row["is_new"] is True and row["found_at"] == T0.isoformat()


def test_refound_listing_keeps_seen_and_first_seen(store):
    store.upsert_listings([listing(price="1.000 €")], T0); store.mark_all_seen(T0)
    assert store.upsert_listings([listing(price="950 €")], T1) == 0
    (row,) = store.visible_listings()
    assert row["is_new"] is False and row["price"] == "950 €" and row["found_at"] == T0.isoformat()


def test_new_stays_new_across_refinds(store):                      # bug 4
    store.upsert_listings([listing()], T0); store.upsert_listings([listing()], T1)
    assert store.visible_listings()[0]["is_new"] is True


def test_hidden_listing_does_not_come_back(store):                 # bug 2
    store.upsert_listings([listing()], T0)
    assert store.hide("kleinanzeigen-1", T0) is True
    assert store.upsert_listings([listing()], T1) == 0 and store.visible_listings() == []
    assert store.hide("nope", T0) is False


def test_missing_twice_is_gone_and_return_revives(store):
    store.upsert_listings([listing(id="howoge-1", source="howoge")], T0)
    assert store.mark_missing("howoge", set(), T1) == []
    assert store.mark_missing("howoge", set(), T2) == ["howoge-1"]
    assert store.visible_listings() == []
    store.upsert_listings([listing(id="howoge-1", source="howoge")], T3)
    assert len(store.visible_listings()) == 1 and store.visible_listings()[0]["found_at"] == T0.isoformat()


def test_missing_counter_resets_when_seen_again(store):
    store.upsert_listings([listing(id="howoge-1", source="howoge")], T0)
    store.mark_missing("howoge", set(), T1); store.upsert_listings([listing(id="howoge-1", source="howoge")], T2)
    assert store.mark_missing("howoge", set(), T3) == []


def _missing_twice(store, keep_fn):
    store.upsert_listings([listing(id="howoge-1", source="howoge")], T0)
    store.mark_missing("howoge", set(), T1, keep_fn=keep_fn)
    return store.mark_missing("howoge", set(), T2, keep_fn=keep_fn)


def test_keep_fn_true_keeps_listing_and_resets_counter(store):
    asked = []
    def keep(row):
        asked.append(row); return True
    assert _missing_twice(store, keep) == []
    assert [r["id"] for r in asked] == ["howoge-1"] and asked[0]["url"]
    (row,) = store.active_listings("howoge")
    assert row["missed_runs"] == 0
    assert store.mark_missing("howoge", set(), T3, keep_fn=keep) == []   # erst nach zwei weiteren
    assert len(asked) == 1


def test_keep_fn_false_marks_gone(store):
    assert _missing_twice(store, lambda row: False) == ["howoge-1"]
    assert store.active_listings("howoge") == []


def test_keep_fn_runs_outside_the_transaction(store):
    def keep(row):
        store.hide("howoge-1", T2)      # BEGIN IMMEDIATE schlaegt in offener Transaktion fehl
        return False
    assert _missing_twice(store, keep) == ["howoge-1"]


def test_listing_refound_while_keep_fn_runs_is_not_clobbered(store):
    def keep(row):
        store.upsert_listings([listing(id="howoge-1", source="howoge")], T3)
        return False
    assert _missing_twice(store, keep) == []
    assert len(store.active_listings("howoge")) == 1


def test_listing_seen_during_check_window_is_not_touched(store):
    def keep(row):
        store._conn.execute("UPDATE listings SET last_seen_at=? WHERE id=?",
                            (T3.isoformat(), row["id"]))
        return False
    assert _missing_twice(store, keep) == []
    (row,) = store.active_listings("howoge")
    assert row["missed_runs"] == 1 and row["last_seen_at"] == T3.isoformat()


def test_keep_fn_none_leaves_row_at_threshold(store):
    assert _missing_twice(store, lambda row: None) == []
    (row,) = store.active_listings("howoge")
    assert row["missed_runs"] == 1


def test_mark_missing_only_touches_its_source(store):
    store.upsert_listings([listing()], T0)
    store.mark_missing("howoge", set(), T1); store.mark_missing("howoge", set(), T2)
    assert len(store.visible_listings()) == 1


def test_none_and_missing_fields_become_empty_strings(store):      # Review Focus 2
    store.upsert_listings([{"id": "gewobag-x", "source": "gewobag", "title": None, "search_name": "s"}], T0)
    (row,) = store.visible_listings()
    assert row["title"] == "" and row["price"] == "" and row["image"] == ""


def test_duplicate_ids_in_one_call_count_once(store):
    assert store.upsert_listings([listing(), listing()], T0) == 1


def test_second_connection_can_write_while_first_is_open(tmp_path):  # Review Focus 1
    a, b = Store(tmp_path / "t.db"), Store(tmp_path / "t.db")
    a.upsert_listings([listing()], T0)
    assert b.hide("kleinanzeigen-1", T1) is True and a.visible_listings() == []


def test_refound_listing_takes_the_search_that_found_it(store):
    store.upsert_listings([listing(search_name="A")], T0)
    store.upsert_listings([listing(search_name="B")], T1)
    assert store.visible_listings()[0]["search_name"] == "B"
    store.upsert_listings([listing(search_name="A"), listing(search_name="B")], T2)
    assert store.visible_listings()[0]["search_name"] == "A"


def test_visible_listings_order_is_deterministic_for_equal_timestamps(store):
    store.upsert_listings([listing(id=f"kleinanzeigen-{n}") for n in ("c", "a", "b")], T0)
    ids = [r["id"] for r in store.visible_listings()]
    assert ids == ["kleinanzeigen-a", "kleinanzeigen-b", "kleinanzeigen-c"]


def test_import_listing_keeps_explicit_timestamps_and_skips_existing_id(store):
    row = {"id": "gewobag-x", "source": "gewobag", "title": "T", "price": None,
           "first_seen_at": "2026-01-01T08:00:00", "last_seen_at": "2026-01-01T08:00:00",
           "seen_at": None}
    store.import_listing(row)
    store.import_listing({**row, "title": "anders"})
    [item] = store.visible_listings()
    assert (item["title"], item["price"], item["found_at"], item["is_new"]) == (
        "T", "", "2026-01-01T08:00:00", True)
    store.import_listing({**row, "id": "gewobag-y", "seen_at": "2026-01-02T08:00:00"})
    assert {i["id"]: i["is_new"] for i in store.visible_listings()}["gewobag-y"] is False
