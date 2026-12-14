import logging
from datetime import datetime, timedelta

from collector import watchdog
from collector.watchdog import Watchdog, read_heartbeat

NOW = datetime(2026, 12, 14, 12, 0)


class FakeTimer:
    instances = []

    def __init__(self, interval, function, args=()):
        self.interval = interval
        self.function = function
        self.args = args
        self.daemon = False
        self.started = False
        FakeTimer.instances.append(self)

    def start(self):
        self.started = True


def make(tmp_path, name="hb", shutdowns=None):
    t = [0.0]
    exits = []
    FakeTimer.instances = []
    wd = Watchdog(tmp_path / name, monotonic_fn=lambda: t[0],
                  now_fn=lambda: NOW, exit_fn=exits.append,
                  timer_factory=FakeTimer,
                  shutdown_fn=(shutdowns.append if shutdowns is not None
                               else (lambda: None)))
    return wd, t, exits


def test_beat_writes_iso_timestamp_to_file(tmp_path):
    wd, _, _ = make(tmp_path)
    wd.beat()
    assert (tmp_path / "hb").read_text() == NOW.isoformat()


def test_not_expired_at_exactly_the_limit_and_expired_after(tmp_path):
    wd, t, _ = make(tmp_path)
    wd.beat()
    t[0] = 1800
    assert wd.expired() is False
    t[0] = 1800.1
    assert wd.expired() is True


def test_beat_resets_the_age(tmp_path):
    wd, t, _ = make(tmp_path)
    wd.beat()
    t[0] = 1700
    wd.beat()
    t[0] = 3400
    assert wd.expired() is False


def test_check_exits_with_code_1_and_logs_alarm_when_expired(tmp_path, caplog):
    shutdowns = []
    wd, t, exits = make(tmp_path, shutdowns=shutdowns)
    wd.beat()
    assert wd.check() is False
    assert exits == [] and FakeTimer.instances == []
    t[0] = 2000
    with caplog.at_level(logging.WARNING):
        assert wd.check() is True
    assert exits == [1]
    assert len(shutdowns) == 1
    timer, = FakeTimer.instances
    assert timer.interval == 10 and timer.daemon is True and timer.started is True
    assert timer.function == wd._exit and timer.args == (1,)
    assert any("[ALARM]" in r.message and "Herzschlag" in r.message
               and r.levelno >= logging.WARNING for r in caplog.records)


def test_exit_timer_is_started_before_anything_is_logged(tmp_path):
    wd, t, exits = make(tmp_path)
    wd.beat()
    t[0] = 2000
    seen = []

    class Recorder(logging.Handler):
        def emit(self, record):
            seen.append([x.started for x in FakeTimer.instances])

    handler = Recorder()
    watchdog.log.addHandler(handler)
    try:
        wd.check()
    finally:
        watchdog.log.removeHandler(handler)
    assert seen == [[True]]


def test_beat_never_raises_when_file_is_not_writable(tmp_path, caplog):
    t = [0.0]
    wd = Watchdog(tmp_path / "fehlt" / "hb", monotonic_fn=lambda: t[0],
                  now_fn=lambda: NOW, exit_fn=lambda c: None)
    with caplog.at_level(logging.WARNING):
        wd.beat()
        t[0] = 1000
        wd.beat()
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1
    t[0] = 2500
    assert wd.expired() is False


def test_start_beats_first_and_runs_a_daemon_thread(tmp_path, monkeypatch):
    created = []

    class FakeThread:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.started = False
            created.append(self)

        def start(self):
            self.started = True

    monkeypatch.setattr(watchdog.threading, "Thread", FakeThread)
    wd, _, _ = make(tmp_path)
    wd.start()
    assert (tmp_path / "hb").exists()
    assert len(created) == 1
    assert created[0].kwargs["daemon"] is True
    assert created[0].started is True


def test_read_heartbeat(tmp_path):
    f = tmp_path / "hb"
    missing = {"heartbeat_at": None, "age_seconds": None, "alive": False}
    assert read_heartbeat(f, NOW) == missing
    f.write_text((NOW - timedelta(seconds=60)).isoformat())
    r = read_heartbeat(f, NOW)
    assert r["age_seconds"] == 60 and r["alive"] is True
    assert r["heartbeat_at"] == (NOW - timedelta(seconds=60)).isoformat()
    f.write_text((NOW - timedelta(seconds=1801)).isoformat())
    assert read_heartbeat(f, NOW)["alive"] is False
    f.write_text("kaputt")
    assert read_heartbeat(f, NOW) == missing
