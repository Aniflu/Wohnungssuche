from datetime import datetime, timedelta

from collector.presence import (MAX_GONE_SHARE, MAX_PAGE_CHECKS_PER_CYCLE, MAX_UNKNOWN_IN_A_ROW, MIN_GONE_FOR_BRAKE, PAUSE_SECONDS, apply_complete_cycle,
                                run_housekeeping)
from collector.sources.base import FetchResult
from conftest import listing

Q = (22, 6)
NIGHT = datetime(2026, 12, 15, 2, 0)
T0 = datetime(2026, 12, 14, 12, 0)


def ok(*ids):
    return FetchResult([listing(id=i, source="howoge") for i in ids],
                       len(ids), 200, True)


ERR = FetchResult.failed("boom")
SUSPECT = FetchResult([], 0, 200, False)


def t(minutes):
    return T0 + timedelta(minutes=minutes)


def store_howoge(store, *ids):
    store.upsert_listings([listing(id=i, source="howoge") for i in ids], T0)


def test_complete_needs_two_full_cycles(store):
    store_howoge(store, "howoge-a", "howoge-b")
    assert apply_complete_cycle(store, "howoge", [ok("howoge-a")], t(1)) == []
    assert apply_complete_cycle(store, "howoge", [ok("howoge-a")], t(2)) == ["howoge-b"]


def test_error_or_suspect_cycle_marks_nothing(store):
    store_howoge(store, "howoge-a", "howoge-b")
    for i in range(4):
        assert apply_complete_cycle(store, "howoge", [ok("howoge-a"), ERR], t(i)) == []
        assert apply_complete_cycle(store, "howoge", [SUSPECT], t(i)) == []
    assert len(store.active_listings("howoge")) == 2


def test_broken_cycle_does_not_reset_or_advance_counter(store):
    store_howoge(store, "howoge-a", "howoge-b")
    assert apply_complete_cycle(store, "howoge", [ok("howoge-a")], t(1)) == []
    assert apply_complete_cycle(store, "howoge", [ok("howoge-a"), ERR], t(2)) == []
    assert apply_complete_cycle(store, "howoge", [ok("howoge-a")], t(3)) == ["howoge-b"]


def test_overlapping_searches_do_not_flap(store):
    store_howoge(store, "howoge-a")
    for i in range(4):
        # a erscheint nur im Ergebnis der zweiten Suche
        assert apply_complete_cycle(store, "howoge", [ok(), ok("howoge-a")], t(i)) == []
    assert len(store.active_listings("howoge")) == 1


def test_source_without_searches_expires_its_listings(store):
    store_howoge(store, "howoge-a")
    assert apply_complete_cycle(store, "howoge", [], t(1)) == []
    assert apply_complete_cycle(store, "howoge", [], t(2)) == ["howoge-a"]


# --- Housekeeping ---

def seed(store, old=10, fresh=2):
    old_items = [listing(id=f"kleinanzeigen-old{i}") for i in range(old)]
    fresh_items = [listing(id=f"kleinanzeigen-new{i}") for i in range(fresh)]
    store.upsert_listings(old_items, NIGHT - timedelta(days=2))
    store.upsert_listings(fresh_items, NIGHT - timedelta(minutes=20))


def no_sleep(s):
    pass


def test_housekeeping_trusts_results_when_controls_are_alive(store):
    seed(store)

    def checker(item):
        if item["id"].startswith("kleinanzeigen-old") and int(item["id"][-1]) < 2:
            return "gone"
        return "alive"

    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=no_sleep)
    assert r.reliable and len(r.gone_ids) == 2
    assert r.checked == 13  # 12 Anzeigen + Wiederholungsprüfung der Kontrolle
    assert store.problems("kleinanzeigen") == []
    assert len(store.active_listings("kleinanzeigen")) == 10


def test_housekeeping_marks_nothing_when_a_control_looks_gone(store):
    seed(store)
    calls = []

    def checker(item):
        calls.append(item["id"])
        return "gone"

    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=no_sleep)
    assert not r.reliable and r.gone_ids == [] and r.checked == 1
    assert len(calls) == 1
    assert calls[0] in r.reason and "gone" in r.reason
    assert store.problems("kleinanzeigen")[0]["kind"] == "housekeeping"
    assert len(store.active_listings("kleinanzeigen")) == 12


def test_housekeeping_without_control_is_unreliable(store):
    store.upsert_listings([listing(id="kleinanzeigen-x")], NIGHT - timedelta(days=1))
    calls = []
    r = run_housekeeping(store, "kleinanzeigen", lambda i: calls.append(i) or "gone",
                         NIGHT, Q, sleep_fn=no_sleep)
    assert not r.reliable and r.reason == "keine Kontrollanzeige"
    assert r.checked == 0 and r.gone_ids == [] and calls == []
    assert store.problems("kleinanzeigen")[0]["detail"] == "keine Kontrollanzeige"
    assert len(store.active_listings("kleinanzeigen")) == 1


def test_evening_listing_counts_as_control_at_2am(store):
    store.upsert_listings([listing(id="kleinanzeigen-x")], datetime(2026, 12, 14, 21, 50))
    r = run_housekeeping(store, "kleinanzeigen", lambda i: "alive", NIGHT, Q,
                         sleep_fn=no_sleep)
    assert r.reliable and r.checked == 1


def test_reliable_run_closes_an_open_housekeeping_problem(store):
    seed(store, old=1, fresh=1)
    store.open_problem("kleinanzeigen", "housekeeping", "", "alt", NIGHT)
    r = run_housekeeping(store, "kleinanzeigen", lambda i: "alive", NIGHT, Q,
                         sleep_fn=no_sleep)
    assert r.reliable
    assert store.problems("kleinanzeigen") == []


def test_unknown_and_raising_checker_keep_the_listing(store):
    seed(store, old=2, fresh=1)

    def checker(item):
        if item["id"] == "kleinanzeigen-old0":
            return "unknown"
        if item["id"] == "kleinanzeigen-old1":
            raise RuntimeError("netz weg")
        return "alive"

    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=no_sleep)
    assert r.reliable and r.gone_ids == [] and r.checked == 3
    assert len(store.active_listings("kleinanzeigen")) == 3


def test_raising_control_makes_run_unreliable(store):
    seed(store, old=1, fresh=1)

    def checker(item):
        raise RuntimeError("netz weg")

    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=no_sleep)
    assert not r.reliable and r.gone_ids == [] and r.checked == 1
    assert len(store.active_listings("kleinanzeigen")) == 2


def test_hidden_listings_are_checked_too(store):
    seed(store, old=1, fresh=1)
    store.hide("kleinanzeigen-old0", NIGHT)
    seen = []

    def checker(item):
        seen.append(item["id"])
        return "gone" if item["id"] == "kleinanzeigen-old0" else "alive"

    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=no_sleep)
    assert "kleinanzeigen-old0" in seen
    assert r.gone_ids == ["kleinanzeigen-old0"]


def test_controls_are_limited_and_newest_first(store):
    for i in range(5):  # new0 ist am ältesten, new4 am neuesten
        store.upsert_listings([listing(id=f"kleinanzeigen-new{i}")],
                              NIGHT - timedelta(minutes=50 - i))
    seen = []

    def checker(item):
        seen.append(item["id"])
        return "gone" if item["id"] == "kleinanzeigen-new1" else "alive"

    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=no_sleep)
    assert r.reliable and r.gone_ids == ["kleinanzeigen-new1"]
    assert seen[:3] == ["kleinanzeigen-new4", "kleinanzeigen-new3",
                        "kleinanzeigen-new2"]
    assert seen[3:5] == ["kleinanzeigen-new1", "kleinanzeigen-new0"]
    assert seen[5:] == ["kleinanzeigen-new4"]  # Wiederholungsprüfung
    assert r.checked == len(seen) == 6


def test_block_starting_mid_run_marks_nothing(store):
    seed(store, old=10, fresh=2)
    calls = []

    def checker(item):
        calls.append(item["id"])
        return "alive" if len(calls) <= 6 else "gone"  # Sperre ab dem 7. Aufruf

    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=no_sleep)
    assert not r.reliable and r.gone_ids == []
    assert "Wiederholungsprüfung" in r.reason and calls[0] in r.reason
    assert calls[-1] == calls[0] and r.checked == 13
    assert len(store.active_listings("kleinanzeigen")) == 12
    assert store.problems("kleinanzeigen")[0]["kind"] == "housekeeping"


def test_end_recheck_is_skipped_when_nothing_is_gone(store):
    seed(store, old=3, fresh=2)
    calls = []
    r = run_housekeeping(store, "kleinanzeigen",
                         lambda i: calls.append(i["id"]) or "alive", NIGHT, Q,
                         sleep_fn=no_sleep)
    assert r.reliable and r.checked == 5 and len(calls) == len(set(calls)) == 5


def test_pause_between_checks(store):
    seed(store, old=3, fresh=2)
    sleeps = []
    r = run_housekeeping(store, "kleinanzeigen", lambda i: "alive", NIGHT, Q,
                         sleep_fn=sleeps.append)
    assert r.checked == 5
    assert sleeps == [PAUSE_SECONDS] * 4 and PAUSE_SECONDS == 3


def test_pause_between_controls_in_unreliable_run(store):
    seed(store, old=0, fresh=3)
    sleeps = []
    states = iter(["alive", "unknown"])
    r = run_housekeeping(store, "kleinanzeigen", lambda i: next(states), NIGHT, Q,
                         sleep_fn=sleeps.append)
    assert not r.reliable and r.checked == 2 and sleeps == [3]
    assert "unknown" in r.reason


def test_log_lines_carry_source_prefix(store, caplog):
    import logging
    caplog.set_level(logging.INFO, logger="collector.presence")
    store.upsert_listings([listing(id="howoge-1", source="howoge")], T0)
    for _ in range(2):
        apply_complete_cycle(store, "howoge", [ok("howoge-2")], T0)
    run_housekeeping(store, "gewobag", lambda i: "alive", NIGHT, Q)
    lines = [r.getMessage() for r in caplog.records]
    assert any(l.startswith("[howoge] Inserat verschwunden") for l in lines)
    assert any(l.startswith("[gewobag] Housekeeping unzuverlässig") for l in lines)
    assert all(l.startswith("[") for l in lines)


def test_present_ids_protect_listings_not_in_the_fetched_pages(store):
    store_howoge(store, "a", "b")
    r = FetchResult([listing(id="a", source="howoge")], 1, 200, True, present_ids={"a", "b"})
    assert apply_complete_cycle(store, "howoge", [r], t(1)) == []
    assert apply_complete_cycle(store, "howoge", [r], t(2)) == []


def test_id_leaving_present_ids_is_gone_after_two_cycles(store):
    store_howoge(store, "a", "b")
    r = FetchResult([listing(id="a", source="howoge"), listing(id="b", source="howoge")],
                    2, 200, True, present_ids={"a"})       # b steht auf der Seite, aber nicht in der ID-Liste
    assert apply_complete_cycle(store, "howoge", [r], t(1)) == []
    assert apply_complete_cycle(store, "howoge", [r], t(2)) == ["b"]


def test_empty_present_ids_is_not_treated_as_missing_field(store):
    store_howoge(store, "a")
    r = FetchResult([listing(id="a", source="howoge")], 1, 200, True, present_ids=set())
    apply_complete_cycle(store, "howoge", [r], t(1))
    assert apply_complete_cycle(store, "howoge", [r], t(2)) == ["a"]


def test_results_with_and_without_present_ids_are_united(store):
    store_howoge(store, "a", "b", "c")
    r1 = FetchResult([], 0, 200, True, present_ids={"a"})
    r2 = ok("b")
    apply_complete_cycle(store, "howoge", [r1, r2], t(1))
    assert apply_complete_cycle(store, "howoge", [r1, r2], t(2)) == ["c"]


def test_consecutive_unknowns_abort_the_run(store):
    seed(store, old=10, fresh=2)
    calls = []

    def checker(item):
        calls.append(item["id"])
        return "alive" if len(calls) <= 2 else "unknown"

    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=no_sleep)
    assert MAX_UNKNOWN_IN_A_ROW == 5
    assert not r.reliable and r.gone_ids == []
    assert len(calls) == 2 + 5 and "5 Prüfungen in Folge ohne Antwort" in r.reason
    assert store.problems("kleinanzeigen")[0]["kind"] == "housekeeping"
    assert len(store.active_listings("kleinanzeigen")) == 12


def test_unknown_streak_is_reset_by_an_answer(store):
    seed(store, old=10, fresh=2)
    seq = iter(["alive", "alive", "alive"] + ["unknown"] * 4 + ["alive"] + ["unknown"] * 4 + ["alive"] * 10)
    r = run_housekeeping(store, "kleinanzeigen", lambda i: next(seq), NIGHT, Q, sleep_fn=no_sleep)
    assert r.reliable


def _gone_checker(n_gone):
    def checker(item):
        i = item["id"]
        return "gone" if i.startswith("kleinanzeigen-old") and int(i[-1]) < n_gone else "alive"
    return checker


def test_brake_caps_nightly_removal(store):
    seed(store, old=8, fresh=2)             # 10 aktiv, 4 waeren weg (40 %) -> Deckel 3
    r = run_housekeeping(store, "kleinanzeigen", _gone_checker(4), NIGHT, Q, sleep_fn=no_sleep)
    assert r.reliable and len(r.gone_ids) == 3
    assert "Bremse: 3 von 4 markiert, Rest folgt in der nächsten Nacht" in r.reason
    assert len(store.active_listings("kleinanzeigen")) == 7
    problems = store.problems("kleinanzeigen")
    assert [p["kind"] for p in problems] == ["housekeeping"]
    assert "Bremse: 3 von 4 markiert" in problems[0]["detail"]


def test_brake_leftover_is_removed_next_night_and_problem_closes(store):
    seed(store, old=8, fresh=2)
    first = run_housekeeping(store, "kleinanzeigen", _gone_checker(4), NIGHT, Q, sleep_fn=no_sleep)
    nxt = NIGHT + timedelta(days=1)
    store.upsert_listings([listing(id=i["id"]) for i in store.active_listings("kleinanzeigen")
         if _gone_checker(4)(i) == "alive"],
                          nxt - timedelta(minutes=20))
    second = run_housekeeping(store, "kleinanzeigen", _gone_checker(4), nxt, Q, sleep_fn=no_sleep)
    assert second.reliable and len(second.gone_ids) == 1 and second.reason is None
    assert set(first.gone_ids).isdisjoint(second.gone_ids)
    assert len(store.active_listings("kleinanzeigen")) == 6
    assert store.problems("kleinanzeigen") == []


def test_brake_marks_oldest_last_seen_first(store):
    for n in range(6):                      # old5 am aeltesten ... old0 am juengsten
        store.upsert_listings([listing(id=f"kleinanzeigen-old{n}")], NIGHT - timedelta(days=10 + n))
    store.upsert_listings([listing(id="kleinanzeigen-new0")], NIGHT - timedelta(minutes=20))
    r = run_housekeeping(store, "kleinanzeigen", _gone_checker(6), NIGHT, Q, sleep_fn=no_sleep)
    assert r.reliable and len(r.gone_ids) == 3     # max(3, floor(0.3*7)=2)
    assert set(r.gone_ids) == {"kleinanzeigen-old3", "kleinanzeigen-old4", "kleinanzeigen-old5"}


def test_brake_does_not_apply_below_minimum(store):
    seed(store, old=8, fresh=2)             # 2 von 10 weg
    r = run_housekeeping(store, "kleinanzeigen", _gone_checker(2), NIGHT, Q, sleep_fn=no_sleep)
    assert r.reliable and len(r.gone_ids) == 2


def test_brake_does_not_apply_to_tiny_stock(store):
    seed(store, old=2, fresh=0)
    store.upsert_listings([listing(id="kleinanzeigen-c")], NIGHT - timedelta(minutes=5))
    r = run_housekeeping(store, "kleinanzeigen", _gone_checker(2), NIGHT, Q, sleep_fn=no_sleep)
    assert r.reliable and len(r.gone_ids) == 2   # 2 von 3 weg, aber unter der Mindestzahl


def test_brake_constants():
    assert MAX_GONE_SHARE == 0.3 and MIN_GONE_FOR_BRAKE == 3


def _complete_store(store):
    store.upsert_listings([listing(id="gewobag-1", source="gewobag"),
                           listing(id="gewobag-2", source="gewobag")], T0)


def _gw_ok(*ids):
    return FetchResult([listing(id=i, source="gewobag") for i in ids], len(ids), 200, True)


def test_check_alive_alive_or_unknown_keeps_gone_removes(store):
    _complete_store(store)
    asked = []
    def check(item):
        asked.append(item["id"])
        return {"gewobag-1": "alive", "gewobag-2": "gone"}[item["id"]]
    assert apply_complete_cycle(store, "gewobag", [_gw_ok()], t(1), check) == []
    assert asked == []                           # unter der Schwelle: keine Einzelabfrage
    assert apply_complete_cycle(store, "gewobag", [_gw_ok()], t(2), check) == ["gewobag-2"]
    assert sorted(asked) == ["gewobag-1", "gewobag-2"]
    assert [i["id"] for i in store.active_listings("gewobag")] == ["gewobag-1"]


def test_check_alive_unknown_or_raising_keeps(store):
    _complete_store(store)
    def check(item):
        if item["id"] == "gewobag-1":
            raise RuntimeError("x")
        return "unknown"
    for i in (1, 2):
        assert apply_complete_cycle(store, "gewobag", [_gw_ok()], t(i), check) == []
    assert len(store.active_listings("gewobag")) == 2


def _many(store, n):
    store.upsert_listings([listing(id=f"gewobag-{i}", source="gewobag") for i in range(n)], T0)


def test_page_checks_are_paced(store):
    _many(store, 3)
    sleeps = []
    apply_complete_cycle(store, "gewobag", [_gw_ok()], t(1), lambda i: "alive", sleeps.append)
    assert sleeps == []
    apply_complete_cycle(store, "gewobag", [_gw_ok()], t(2), lambda i: "alive", sleeps.append)
    assert sleeps == [PAUSE_SECONDS, PAUSE_SECONDS]


def test_page_checks_per_cycle_are_capped(store):
    _many(store, 7)
    asked = []
    def check(item):
        asked.append(item["id"]); return "gone"
    apply_complete_cycle(store, "gewobag", [_gw_ok()], t(1), check, lambda s: None)
    gone = apply_complete_cycle(store, "gewobag", [_gw_ok()], t(2), check, lambda s: None)
    assert len(asked) == MAX_PAGE_CHECKS_PER_CYCLE == len(gone)
    assert len(store.active_listings("gewobag")) == 2
    gone2 = apply_complete_cycle(store, "gewobag", [_gw_ok()], t(3), check, lambda s: None)
    assert len(gone2) == 2 and store.active_listings("gewobag") == []
