import sqlite3
from datetime import datetime, timedelta

import pytest
from collector.store import Store
from conftest import listing

T0 = datetime(2026, 12, 14, 10)


def run(store, at, outcome="ok", source="kleinanzeigen", search="s1", **over):
    args = dict(duration_ms=100, http_status=200, raw_count=5, kept_count=3,
                new_count=1, error=None)
    args.update(over)
    store.record_run(source, search, at, outcome=outcome, **args)


def test_last_ok_run_ignores_errors(store):
    run(store, T0, "ok")
    run(store, T0 + timedelta(minutes=5), "error", http_status=503, error="boom")
    assert store.last_run("kleinanzeigen", "s1")["outcome"] == "error"
    assert store.last_ok_run("kleinanzeigen", "s1")["started_at"] == T0.isoformat()
    assert store.first_run("kleinanzeigen", "s1")["started_at"] == T0.isoformat()
    assert store.last_ok_run("kleinanzeigen", "other") is None
    assert store.last_run("kleinanzeigen", "other") is None
    assert store.first_run("kleinanzeigen", "other") is None


def test_runs_since_counts_only_later_runs(store):
    for minutes in (0, 5, 10):
        run(store, T0 + timedelta(minutes=minutes))
    run(store, T0 + timedelta(minutes=20), search="s2")
    assert store.runs_since("kleinanzeigen", "s1", T0 + timedelta(minutes=5)) == 1
    assert store.runs_since("kleinanzeigen", "s1", T0 - timedelta(minutes=1)) == 3


def test_state_upsert_keeps_other_fields(store):
    assert store.get_state("gewobag") == {"next_due_at": None, "last_housekeeping_label": None}
    store.set_state("gewobag", next_due_at=T0.isoformat())
    store.set_state("gewobag", last_housekeeping_label="2026-12-14")
    assert store.get_state("gewobag") == {"next_due_at": T0.isoformat(),
                                          "last_housekeeping_label": "2026-12-14"}


def test_open_problem_is_idempotent_and_keeps_since(store):
    assert store.open_problem("howoge", "fetch", "s1", "erst", T0) is True
    assert store.open_problem("howoge", "fetch", "s1", "dann", T0 + timedelta(hours=1)) is False
    (p,) = store.problems()
    assert p["since"] == T0.isoformat() and p["detail"] == "dann"
    assert p["last_alert_at"] is None
    store.mark_alerted("howoge", "fetch", "s1", T0 + timedelta(hours=2))
    assert store.problems("howoge")[0]["last_alert_at"] == (T0 + timedelta(hours=2)).isoformat()
    assert store.problems("gewobag") == []


def test_close_problem_reports_whether_it_existed(store):
    store.open_problem("howoge", "config", "", "d", T0)
    assert store.close_problem("howoge", "config", "") is True
    assert store.close_problem("howoge", "config", "") is False
    assert store.problems() == []


def test_problems_are_keyed_by_subject(store):
    assert store.open_problem("kleinanzeigen", "fetch", "s1", "a", T0) is True
    assert store.open_problem("kleinanzeigen", "fetch", "s2", "b", T0 + timedelta(minutes=1)) is True
    assert [p["subject"] for p in store.problems()] == ["s1", "s2"]
    assert store.close_problem("kleinanzeigen", "fetch", "s1") is True
    assert [p["subject"] for p in store.problems()] == ["s2"]


def test_prune_removes_old_runs_and_long_gone_listings(store):
    now = datetime(2026, 12, 14, 12)
    run(store, now - timedelta(days=15), search="old")
    run(store, now - timedelta(days=13), search="young")
    store.upsert_listings([listing(id=f"kleinanzeigen-{n}")
                           for n in ("old", "young", "hidden")], T0)
    store.mark_gone(["kleinanzeigen-old"], now - timedelta(days=31))
    store.mark_gone(["kleinanzeigen-young"], now - timedelta(days=29))
    store.hide("kleinanzeigen-hidden", now - timedelta(days=60))
    assert store.prune(now) == (1, 1)
    assert store.first_run("kleinanzeigen", "old") is None
    assert store.first_run("kleinanzeigen", "young") is not None
    left = {r["id"] for r in store._conn.execute("SELECT id FROM listings")}
    assert left == {"kleinanzeigen-young", "kleinanzeigen-hidden"}


class _LockedConn:
    """Proxy: der WAL-Wechsel scheitert die ersten `fails`-mal mit 'database is locked'."""

    def __init__(self, conn, fails):
        self._conn, self.fails, self.attempts = conn, fails, 0

    def execute(self, sql, *args):
        if sql == "PRAGMA journal_mode=WAL":
            self.attempts += 1
            if self.attempts <= self.fails:
                raise sqlite3.OperationalError("database is locked")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __setattr__(self, name, value):
        if name in ("_conn", "fails", "attempts"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._conn, name, value)


def _patched_store(tmp_path, monkeypatch, fails):
    real = sqlite3.connect
    holder = {}

    def fake(*a, **kw):
        holder["conn"] = _LockedConn(real(*a, **kw), fails)
        return holder["conn"]

    monkeypatch.setattr("collector.store.sqlite3.connect", fake)
    sleeps = []
    return holder, sleeps, lambda: Store(tmp_path / "t.db", sleep_fn=sleeps.append)


def test_wal_switch_retries_when_database_is_locked(tmp_path, monkeypatch):
    holder, sleeps, make = _patched_store(tmp_path, monkeypatch, fails=3)
    make().close()
    assert holder["conn"].attempts == 4
    assert sleeps == [0.5, 0.5, 0.5]


def test_wal_switch_gives_up_after_ten_retries(tmp_path, monkeypatch):
    holder, sleeps, make = _patched_store(tmp_path, monkeypatch, fails=99)
    with pytest.raises(sqlite3.OperationalError):
        make()
    assert holder["conn"].attempts == 11
    assert len(sleeps) == 10


def test_other_operational_errors_are_not_retried(tmp_path, monkeypatch):
    holder, sleeps, make = _patched_store(tmp_path, monkeypatch, fails=0)
    orig = _LockedConn.execute

    def boom(self, sql, *a):
        if sql == "PRAGMA journal_mode=WAL":
            raise sqlite3.OperationalError("disk I/O error")
        return orig(self, sql, *a)

    monkeypatch.setattr(_LockedConn, "execute", boom)
    with pytest.raises(sqlite3.OperationalError):
        make()
    assert sleeps == []
