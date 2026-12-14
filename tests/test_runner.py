import random
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from collector.runner import TICK_SECONDS, Runner
from collector.sources.base import FetchResult
from conftest import listing

DAY = datetime(2026, 12, 14, 12, 0)
NIGHT_0300 = datetime(2026, 12, 15, 3, 0)


class FakeClock:
    def __init__(self, now):
        self.now = now
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += timedelta(seconds=seconds)


class StubConfig:
    def __init__(self, cfgs, errors=None):
        self.cfgs = cfgs
        self.errors = errors or {}

    def load(self, source):
        return self.cfgs[source], self.errors.get(source)


def cfg(searches=("s1",), **extra):
    return {"searches": [{"name": n} for n in searches], **extra}


def ok(*ids, source="howoge"):
    return FetchResult([listing(id=i, source=source) for i in ids],
                       len(ids), 200, True)


def fake_source(name="howoge", mode="partial", results=None, alive=None):
    queue = list(results or [])
    calls = []

    def fetch(search):
        calls.append(search["name"])
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    mod = SimpleNamespace(NAME=name, INVENTORY_MODE=mode, fetch=fetch,
                          calls=calls, alive_calls=[])
    if alive is not None:
        def check_alive(item):
            mod.alive_calls.append(item["id"])
            return alive
        mod.check_alive = check_alive
    return mod


def make(store, clock, sources, cfgs, errors=None):
    return Runner(store, {s.NAME: s for s in sources},
                  StubConfig(cfgs, errors), now_fn=clock,
                  sleep_fn=clock.sleep, rng=random.Random(0))


def test_first_tick_fetches_and_schedules_next_run(store):
    clock = FakeClock(DAY)
    src = fake_source(results=[ok("howoge-1")])
    make(store, clock, [src], {"howoge": cfg(check_interval_seconds=600)}).tick()
    assert src.calls == ["s1"]
    due = datetime.fromisoformat(store.get_state("howoge")["next_due_at"])
    delta = (due - clock.now).total_seconds()
    assert 600 * 0.7 <= delta <= 600 * 1.3
    assert store.last_run("howoge", "s1")["outcome"] == "ok"
    assert store.last_run("howoge", "s1")["new_count"] == 1


def test_not_due_means_no_fetch(store):
    clock = FakeClock(DAY)
    store.set_state("howoge", next_due_at=(DAY + timedelta(minutes=2)).isoformat())
    src = fake_source(results=[ok("howoge-1")])
    make(store, clock, [src], {"howoge": cfg()}).tick()
    assert src.calls == []


def test_overdue_after_restart_fetches_immediately(store):
    clock = FakeClock(DAY)
    store.set_state("howoge", next_due_at=(DAY - timedelta(hours=2)).isoformat())
    src = fake_source(results=[ok("howoge-1")])
    make(store, clock, [src], {"howoge": cfg()}).tick()
    assert src.calls == ["s1"]


def test_far_future_next_due_is_treated_as_due(store):
    clock = FakeClock(DAY)
    store.set_state("howoge", next_due_at=(DAY + timedelta(days=3)).isoformat())
    src = fake_source(results=[ok("howoge-1")])
    make(store, clock, [src], {"howoge": cfg()}).tick()
    assert src.calls == ["s1"]
    due = datetime.fromisoformat(store.get_state("howoge")["next_due_at"])
    assert due < DAY + timedelta(hours=1)


def test_no_fetch_in_quiet_hours_and_fetch_resumes_at_six(store):
    clock = FakeClock(datetime(2026, 12, 15, 1, 0))
    src = fake_source(results=[ok("howoge-1")])
    runner = make(store, clock, [src], {"howoge": cfg()})
    runner.tick()
    assert src.calls == []
    clock.now = datetime(2026, 12, 15, 6, 0)
    runner.tick()
    assert src.calls == ["s1"]


def test_restart_at_3am_runs_housekeeping_once_then_waits_for_6(store):
    store.upsert_listings([listing(id="howoge-1", source="howoge")],
                          NIGHT_0300 - timedelta(minutes=10))
    clock = FakeClock(NIGHT_0300)
    src = fake_source(results=[ok("howoge-1")], alive="alive")
    runner = make(store, clock, [src], {"howoge": cfg()})
    runner.tick()
    assert src.alive_calls == ["howoge-1"]
    assert store.get_state("howoge")["last_housekeeping_label"] == "2026-12-14"
    clock.now = NIGHT_0300 + timedelta(minutes=1)
    runner.tick()
    assert src.alive_calls == ["howoge-1"]
    assert src.calls == []
    clock.now = datetime(2026, 12, 15, 6, 0)
    runner.tick()
    assert src.calls == ["s1"]


def test_housekeeping_runs_once_per_night_even_if_unreliable(store):
    # keine Kontrollanzeige -> unzuverlaessig, trotzdem nur ein Versuch
    clock = FakeClock(NIGHT_0300)
    src = fake_source(results=[ok("howoge-1")], alive="alive")
    runner = make(store, clock, [src], {"howoge": cfg()})
    runner.tick()
    assert store.get_state("howoge")["last_housekeeping_label"] == "2026-12-14"
    assert [p["kind"] for p in store.problems("howoge")] == ["housekeeping"]
    store.upsert_listings([listing(id="howoge-1", source="howoge")], clock.now)
    clock.now += timedelta(minutes=1)
    runner.tick()
    assert src.alive_calls == []


def test_complete_source_gets_no_nightly_check(store):
    store.upsert_listings([listing(id="gewobag-1", source="gewobag")],
                          NIGHT_0300 - timedelta(minutes=10))
    clock = FakeClock(NIGHT_0300)
    src = fake_source("gewobag", "complete", [ok("gewobag-1", source="gewobag")],
                      alive="alive")
    make(store, clock, [src], {"gewobag": cfg()}).tick()
    assert src.alive_calls == []
    assert store.get_state("gewobag")["last_housekeeping_label"] is None


def test_crashing_source_does_not_stop_the_others(store):
    clock = FakeClock(DAY)
    a = fake_source("kleinanzeigen", results=[RuntimeError("kaputt")])
    b = fake_source("howoge", results=[ok("howoge-1")])
    make(store, clock, [a, b], {"kleinanzeigen": cfg(), "howoge": cfg()}).tick()
    assert b.calls == ["s1"]
    run = store.last_run("kleinanzeigen", "s1")
    assert run["outcome"] == "error"
    assert "kaputt" in run["error"]


def test_source_failing_outside_fetch_does_not_stop_the_others(store):
    clock = FakeClock(DAY)
    a = fake_source("kleinanzeigen", results=[ok("kleinanzeigen-1", source="kleinanzeigen")])
    b = fake_source("howoge", results=[ok("howoge-1")])
    runner = make(store, clock, [a, b], {"kleinanzeigen": cfg(), "howoge": cfg()})
    runner.config_cache.cfgs["kleinanzeigen"] = {}  # settings() wirft KeyError
    runner.tick()
    assert b.calls == ["s1"]


def test_failed_run_stores_no_listings(store):
    clock = FakeClock(DAY)
    suspect = FetchResult([listing(id="howoge-9", source="howoge")], 1, 200, False)
    src = fake_source(results=[suspect])
    make(store, clock, [src], {"howoge": cfg()}).tick()
    assert store.active_listings("howoge") == []
    run = store.last_run("howoge", "s1")
    assert run["outcome"] == "suspect"
    assert run["new_count"] == 0


def test_invalid_config_keeps_collecting_and_opens_config_problem(store):
    clock = FakeClock(DAY)
    src = fake_source(results=[ok("howoge-1")])
    make(store, clock, [src], {"howoge": cfg()}, {"howoge": "kaputt"}).tick()
    assert src.calls == ["s1"]
    problems = store.problems("howoge")
    assert [p["kind"] for p in problems] == ["config"]
    assert "kaputt" in problems[0]["detail"]


def test_complete_source_expires_missing_listing_after_two_cycles(store):
    clock = FakeClock(DAY)
    store.upsert_listings([listing(id="gewobag-old", source="gewobag")],
                          DAY - timedelta(days=1))
    src = fake_source("gewobag", "complete",
                      [ok("gewobag-1", source="gewobag")])
    runner = make(store, clock, [src], {"gewobag": cfg()})
    runner.tick()
    assert [i["id"] for i in store.active_listings("gewobag")
            if i["id"] == "gewobag-old"] == ["gewobag-old"]
    clock.now += timedelta(hours=1)
    runner.tick()
    assert "gewobag-old" not in {i["id"] for i in store.active_listings("gewobag")}


def test_pause_between_searches_is_2_to_6_seconds(store):
    clock = FakeClock(DAY)
    src = fake_source(results=[ok("howoge-1")])
    make(store, clock, [src], {"howoge": cfg(("a", "b", "c"))}).tick()
    assert src.calls == ["a", "b", "c"]
    assert len(clock.sleeps) == 2
    assert all(2 <= s <= 6 for s in clock.sleeps)


def test_run_forever_survives_a_failing_tick(store):
    clock = FakeClock(DAY)
    runner = make(store, clock, [], {})
    ticks = []

    class Stop(Exception):
        pass

    def tick():
        ticks.append(1)
        if len(ticks) == 1:
            raise RuntimeError("boom")

    def sleep(seconds):
        assert seconds == TICK_SECONDS
        if len(ticks) == 2:
            raise Stop
    runner.tick = tick
    runner.sleep_fn = sleep
    with pytest.raises(Stop):
        runner.run_forever()
    assert len(ticks) == 2


def test_failing_cycle_is_still_scheduled(store, monkeypatch):
    clock = FakeClock(DAY)
    a = fake_source("kleinanzeigen", results=[ok("kleinanzeigen-1", source="kleinanzeigen")])
    b = fake_source("howoge", results=[ok("howoge-1")])
    runner = make(store, clock, [a, b],
                  {"kleinanzeigen": cfg(check_interval_seconds=600), "howoge": cfg()})
    real = store.upsert_listings

    def upsert(listings, now):
        if listings and listings[0]["source"] == "kleinanzeigen":
            raise RuntimeError("kaputtes Inserat")
        return real(listings, now)
    monkeypatch.setattr(store, "upsert_listings", upsert)
    runner.tick()
    assert b.calls == ["s1"]
    due = datetime.fromisoformat(store.get_state("kleinanzeigen")["next_due_at"])
    assert 600 * 0.7 <= (due - clock.now).total_seconds() <= 600 * 1.3
    clock.now += timedelta(seconds=30)
    runner.tick()
    assert a.calls == ["s1"]


def test_heartbeat_at_tick_start_and_after_each_search(store):
    beats = []
    clock = FakeClock(DAY)
    src = fake_source(results=[ok("howoge-1")])
    runner = make(store, clock, [src], {"howoge": cfg(("s1", "s2"))})
    runner.heartbeat_fn = lambda: beats.append(1)
    runner.tick()
    assert src.calls == ["s1", "s2"]
    assert len(beats) == 3


def test_heartbeat_even_when_nothing_is_due(store):
    beats = []
    clock = FakeClock(DAY)
    src = fake_source(results=[ok("howoge-1")])
    runner = make(store, clock, [src], {"howoge": cfg()})
    runner.tick()
    runner.heartbeat_fn = lambda: beats.append(1)
    runner.tick()
    assert src.calls == ["s1"]
    assert len(beats) == 1


def test_heartbeat_during_nightly_check_pauses(store):
    beats = []
    store.upsert_listings([listing(id=f"howoge-{i}", source="howoge")
                           for i in range(1, 4)],
                          NIGHT_0300 - timedelta(minutes=10))
    clock = FakeClock(NIGHT_0300)
    src = fake_source(results=[ok("howoge-1")], alive="alive")
    runner = make(store, clock, [src], {"howoge": cfg()})
    runner.heartbeat_fn = lambda: beats.append(1)
    runner.tick()
    assert len(src.alive_calls) >= 3
    assert len(beats) > 1
    assert len(beats) >= len(clock.sleeps)


def test_failing_heartbeat_fn_does_not_stop_the_tick(store):
    def boom():
        raise RuntimeError("kaputt")

    clock = FakeClock(DAY)
    src = fake_source(results=[ok("howoge-1")])
    runner = make(store, clock, [src], {"howoge": cfg()})
    runner.heartbeat_fn = boom
    runner.tick()
    assert src.calls == ["s1"]


def _with_notice(notice, ok_result=True):
    res = ok("howoge-1")
    if not ok_result:
        res = FetchResult([], 0, 500, False, "HTTP 500")
    res.notice = notice
    return res


def test_notice_on_ok_result_opens_problem_and_empty_notice_closes_it(store):
    clock = FakeClock(DAY)
    src = fake_source(mode="complete", results=[_with_notice("x"), _with_notice("")])
    runner = make(store, clock, [src], {"howoge": cfg(check_interval_seconds=60)})
    runner.tick()
    [p] = store.problems("howoge")
    assert (p["kind"], p["subject"]) == ("housekeeping", "s1")
    clock.now += timedelta(hours=1)
    runner.tick()
    assert store.problems("howoge") == []


def test_notice_is_ignored_on_failed_result_and_none_changes_nothing(store):
    clock = FakeClock(DAY)
    src = fake_source(mode="complete", results=[
        _with_notice("x", ok_result=False), _with_notice("alt"), _with_notice(None)])
    runner = make(store, clock, [src], {"howoge": cfg(check_interval_seconds=60)})
    runner.tick()
    assert [p for p in store.problems("howoge") if p["kind"] == "housekeeping"] == []
    clock.now += timedelta(hours=1)
    runner.tick()
    assert [p["subject"] for p in store.problems("howoge") if p["kind"] == "housekeeping"] == ["s1"]
    clock.now += timedelta(hours=1)
    runner.tick()
    assert [p["subject"] for p in store.problems("howoge") if p["kind"] == "housekeeping"] == ["s1"]


def test_complete_source_with_check_alive_gets_it_passed(store):
    clock = FakeClock(DAY)
    store.upsert_listings([listing(id="gewobag-old", source="gewobag")], DAY - timedelta(days=1))
    src = fake_source("gewobag", "complete", [ok("gewobag-1", source="gewobag")], alive="alive")
    runner = make(store, clock, [src], {"gewobag": cfg()})
    runner.tick()
    clock.now += timedelta(hours=1)
    runner.tick()
    assert src.alive_calls == ["gewobag-old"]
    assert "gewobag-old" in {i["id"] for i in store.active_listings("gewobag")}


def test_housekeeping_exception_still_sets_the_night_stamp(store, caplog, monkeypatch):
    store.upsert_listings([listing(id="howoge-1", source="howoge")],
                          NIGHT_0300 - timedelta(minutes=10))
    clock = FakeClock(NIGHT_0300)
    src = fake_source(results=[ok("howoge-1")], alive="alive")
    runner = make(store, clock, [src], {"howoge": cfg()})
    def boom(*a, **k):
        raise RuntimeError("kaputt")
    monkeypatch.setattr("collector.presence.run_housekeeping", boom)
    runner.tick()
    assert store.get_state("howoge")["last_housekeeping_label"] == "2026-12-14"
    assert "kaputt" in caplog.text
    clock.now += timedelta(seconds=30)
    runner.tick()
    assert src.alive_calls == []


def test_check_alive_and_sleep_are_passed_to_complete_cycle(store, monkeypatch):
    seen = []
    monkeypatch.setattr("collector.presence.apply_complete_cycle",
                        lambda *a, **k: seen.append(k))
    clock = FakeClock(DAY)
    with_alive = fake_source("gewobag", "complete", [ok("gewobag-1", source="gewobag")], alive="alive")
    without = fake_source("howoge", "complete", [ok("howoge-1")])
    make(store, clock, [with_alive, without],
         {"gewobag": cfg(), "howoge": cfg()}).tick()
    assert sorted((k["check_alive"] is None) for k in seen) == [False, True]
    assert all(k["sleep_fn"] == clock.sleep for k in seen)
