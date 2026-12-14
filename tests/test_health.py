import logging
from datetime import datetime, timedelta

from collector import health

QUIET = (22, 6)
SRC = "gewobag"


def at(hm, day=14):
    h, m = map(int, hm.split(":"))
    return datetime(2026, 12, day, h, m)


def run(store, when, outcome="error", search="A", source=SRC):
    ok = outcome == "ok"
    store.record_run(source, search, when, 100, outcome,
                     200 if outcome != "error" else None,
                     5 if ok else 0, 0, 0,
                     None if ok else "Zeitüberschreitung")


def step(store, when, outcome="error", search="A", source=SRC):
    """Lauf aufzeichnen und direkt bewerten, wie der Sammler es tut."""
    run(store, when, outcome, search, source)
    health.evaluate_fetch(store, source, search, when, QUIET)


def kinds(store, source=SRC):
    return [(p["kind"], p["subject"]) for p in store.problems(source)]


def test_single_failure_opens_nothing(store):
    step(store, at("10:00"), "ok")
    step(store, at("10:40"))
    assert store.problems() == []


def test_three_failures_over_30_active_minutes_open_fetch_problem(store):
    step(store, at("10:00"), "ok")
    step(store, at("10:10"))
    step(store, at("10:20"))
    assert store.problems() == []
    step(store, at("10:35"))
    assert kinds(store) == [("fetch", "A")]
    assert "Zeitüberschreitung" in store.problems()[0]["detail"]


def test_three_failures_within_20_minutes_open_nothing(store):
    step(store, at("10:00"), "ok")
    for hm in ("10:05", "10:10", "10:15", "10:20"):
        step(store, at(hm))
    assert store.problems() == []


def test_night_does_not_count(store):
    step(store, at("21:55"), "ok")
    for hm in ("06:01", "06:06", "06:11"):
        step(store, at(hm, day=15))
    assert store.problems() == []
    step(store, at("06:30", day=15))
    assert kinds(store) == [("fetch", "A")]


def test_ok_run_closes_problem(store):
    step(store, at("10:00"), "ok")
    for hm in ("10:10", "10:20", "10:35"):
        step(store, at(hm))
    assert kinds(store) == [("fetch", "A")]
    step(store, at("10:50"), "ok")
    assert store.problems() == []


def test_never_ok_search_uses_first_run_as_baseline(store):
    step(store, at("10:00"))
    step(store, at("10:20"))
    assert store.problems() == []
    step(store, at("10:35"))
    assert kinds(store) == [("fetch", "A")]


def test_suspect_detail(store):
    step(store, at("10:00"), "ok")
    for hm in ("10:10", "10:20", "10:35"):
        step(store, at(hm), "suspect")
    assert store.problems()[0]["detail"] == (
        "Antwort ohne erkennbare Trefferseite (HTTP 200, 0 Rohtreffer)")


def test_problems_are_per_search(store):
    step(store, at("10:00"), "ok", "A")
    step(store, at("10:00"), "ok", "B")
    for hm in ("10:10", "10:20", "10:35"):
        step(store, at(hm), "error", "A")
        step(store, at(hm), "ok", "B")
    assert kinds(store) == [("fetch", "A")]
    rep = health.report(store, {SRC: ["A", "B"]})
    assert rep[SRC]["healthy"] is False


def test_removed_search_closes_its_problem(store):
    step(store, at("10:00"), "ok")
    for hm in ("10:10", "10:20", "10:35"):
        step(store, at(hm))
    health.sync_searches(store, SRC, ["A"])
    assert kinds(store) == [("fetch", "A")]
    health.sync_searches(store, SRC, ["B"])
    assert store.problems() == []


def test_ok_fetch_does_not_close_config_or_housekeeping_problem(store):
    store.open_problem(SRC, "housekeeping", "", "unklar", at("09:00"))
    health.set_config_problem(store, SRC, "kaputt", at("09:00"))
    step(store, at("10:00"), "ok")
    assert sorted(kinds(store)) == [("config", ""), ("housekeeping", "")]
    health.sync_searches(store, SRC, [])
    assert len(store.problems()) == 2


def test_config_problem_opens_and_closes(store):
    health.set_config_problem(store, SRC, "kein JSON", at("09:00"))
    p = store.problems()[0]
    assert (p["kind"], p["detail"]) == ("config", "Config ungültig: kein JSON")
    health.set_config_problem(store, SRC, None, at("09:30"))
    assert store.problems() == []


def test_alert_once_then_again_after_24h(store, monkeypatch):
    texts = []
    monkeypatch.setattr(health, "alert", texts.append)
    health.set_config_problem(store, SRC, "kaputt", at("09:00"))
    store.open_problem(SRC, "fetch", "A", "Zeitüberschreitung", at("09:00"))
    assert health.send_alerts(store, at("10:00")) == 2
    assert health.send_alerts(store, at("10:00")) == 0
    assert health.send_alerts(store, at("10:00") + timedelta(hours=23)) == 0
    assert health.send_alerts(store, at("10:00") + timedelta(hours=25)) == 2
    assert ("[gewobag] fetch „A“: Zeitüberschreitung (seit "
            + at("09:00").isoformat() + ")") in texts
    assert any(t.startswith("[gewobag] config: Config ungültig: kaputt")
               for t in texts)


def test_alert_logs_with_prefix(caplog):
    with caplog.at_level(logging.WARNING):
        health.alert("hallo")
    assert "[ALARM] hallo" in caplog.text


def test_transitions_are_logged_once(store, caplog):
    step(store, at("10:00"), "ok")
    with caplog.at_level(logging.INFO):
        for hm in ("10:10", "10:20", "10:35", "10:45"):
            step(store, at(hm))
        opened = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(opened) == 1
        step(store, at("11:00"), "ok")
        step(store, at("11:10"), "ok")
    closed = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(closed) == 1


def test_report_shape_for_source_without_runs(store):
    rep = health.report(store, {"howoge": ["X"]})
    assert rep == {"howoge": {"healthy": True, "problems": [], "searches": [{
        "name": "X", "last_run_at": None, "last_outcome": None,
        "last_ok_at": None, "last_raw_count": None, "last_error": None}]}}


def test_report_with_runs_and_problems(store):
    step(store, at("10:00"), "ok")
    for hm in ("10:10", "10:20", "10:35"):
        step(store, at(hm))
    rep = health.report(store, {SRC: ["A"]})[SRC]
    assert rep["healthy"] is False
    assert rep["problems"][0]["kind"] == "fetch"
    assert set(rep["problems"][0]) == {"kind", "subject", "since", "detail"}
    s = rep["searches"][0]
    assert s["last_run_at"] == at("10:35").isoformat()
    assert s["last_outcome"] == "error"
    assert s["last_ok_at"] == at("10:00").isoformat()
    assert s["last_raw_count"] == 0
    assert s["last_error"] == "Zeitüberschreitung"


def test_inventory_notice_opens_housekeeping_problem_for_the_search(store):
    health.set_inventory_problem(store, SRC, "A", "Voller Lauf 3-mal gescheitert", at("10:00"))
    [p] = store.problems(SRC)
    assert (p["kind"], p["subject"]) == ("housekeeping", "A")
    assert p["detail"].startswith("Bestandsabgleich: ")
    health.set_inventory_problem(store, SRC, "A", "anderer Text", at("11:00"))
    assert kinds(store) == [("housekeeping", "A")]


def test_empty_notice_closes_it_and_none_leaves_it(store):
    health.set_inventory_problem(store, SRC, "A", "kaputt", at("10:00"))
    health.set_inventory_problem(store, SRC, "A", None, at("10:30"))
    assert kinds(store) == [("housekeeping", "A")]
    health.set_inventory_problem(store, SRC, "A", "", at("11:00"))
    assert store.problems(SRC) == []


def test_sync_searches_closes_inventory_problem_of_removed_search_only(store):
    store.open_problem(SRC, "housekeeping", "s1", "x", at("10:00"))
    store.open_problem(SRC, "housekeeping", "", "Nachtlauf", at("10:00"))
    store.open_problem(SRC, "fetch", "s1", "y", at("10:00"))
    health.sync_searches(store, SRC, ["s2"])
    assert kinds(store) == [("housekeeping", "")]


def _cfg(interval=300, quiet=(22, 6)):
    return {SRC: {"interval": interval, "quiet": quiet}}


def test_source_without_searches_is_unhealthy_without_db_problem(store):
    rep = health.report(store, {SRC: []})[SRC]
    assert rep["healthy"] is False
    assert rep["problems"] == [{"kind": "config", "subject": "", "since": None,
                                "detail": "Keine Suche konfiguriert"}]
    assert store.problems(SRC) == []


def test_stale_search_is_reported_with_minutes(store):
    run(store, at("10:00"), "ok")
    rep = health.report(store, {SRC: ["A"]}, now=at("11:00"), settings=_cfg())[SRC]
    assert rep["healthy"] is False
    [p] = rep["problems"]
    assert (p["kind"], p["subject"], p["since"]) == ("fetch", "A", None)
    assert p["detail"] == "Seit 60 Minuten kein Abruf"
    assert store.problems(SRC) == []


def test_recent_search_is_healthy_and_threshold_is_3_intervals(store):
    run(store, at("10:00"), "ok")
    # Intervall 600 s: Schwelle max(30, 30) = 30 min; Intervall 1800 s: 90 min
    assert health.report(store, {SRC: ["A"]}, now=at("10:25"),
                         settings=_cfg(600))[SRC]["healthy"] is True
    assert health.report(store, {SRC: ["A"]}, now=at("11:00"),
                         settings=_cfg(1800))[SRC]["healthy"] is True
    assert health.report(store, {SRC: ["A"]}, now=at("11:31"),
                         settings=_cfg(1800))[SRC]["healthy"] is False


def test_failed_runs_count_as_runs_for_staleness(store):
    run(store, at("10:55"), "error")
    assert health.report(store, {SRC: ["A"]}, now=at("11:00"),
                         settings=_cfg())[SRC]["healthy"] is True


def test_staleness_ignores_quiet_hours(store):
    run(store, at("21:50"), "ok")
    now = datetime(2026, 12, 15, 6, 10)  # 10 + 10 aktive Minuten
    assert health.report(store, {SRC: ["A"]}, now=now,
                         settings=_cfg())[SRC]["healthy"] is True
    assert health.report(store, {SRC: ["A"]}, now=datetime(2026, 12, 15, 6, 40),
                         settings=_cfg())[SRC]["healthy"] is False


def test_never_run_search_flagged_only_when_heartbeat_is_old(store):
    kw = dict(now=at("12:00"), settings=_cfg())
    assert health.report(store, {SRC: ["A"]}, **kw)[SRC]["healthy"] is True
    fresh = health.report(store, {SRC: ["A"]}, heartbeat_at=at("11:59"), **kw)
    assert fresh[SRC]["healthy"] is True
    old = health.report(store, {SRC: ["A"]}, heartbeat_at=at("11:00"), **kw)[SRC]
    assert old["healthy"] is False
    assert old["problems"][0]["detail"] == "Seit 60 Minuten kein Abruf"


def test_report_without_now_does_not_check_staleness(store):
    run(store, at("01:00"), "ok")
    assert health.report(store, {SRC: ["A"]})[SRC]["healthy"] is True
