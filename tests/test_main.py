import pytest

from collector import __main__ as m
from collector import watchdog


def test_main_wires_watchdog_beat_into_runner(monkeypatch, tmp_path):
    calls = {}

    class FakeWatchdog:
        def __init__(self, path):
            calls["path"] = path

        def start(self):
            calls["started"] = True

        def beat(self):
            pass

    class FakeRunner:
        def __init__(self, store, sources, cache, **kwargs):
            calls["kwargs"] = kwargs

        def run_forever(self):
            calls["ran"] = True

    monkeypatch.setattr(m, "DATA_DIR", tmp_path)
    monkeypatch.setattr(m, "setup_logging", lambda: None)
    monkeypatch.setattr(m, "Store", lambda path: object())
    monkeypatch.setattr(m, "migrate_legacy", lambda *a: None)
    monkeypatch.setattr(m, "Watchdog", FakeWatchdog)
    monkeypatch.setattr(m, "Runner", FakeRunner)
    m.main()
    assert calls["started"] is True and calls["ran"] is True
    assert calls["kwargs"]["heartbeat_fn"].__func__ is FakeWatchdog.beat


class Stop(BaseException):
    pass


def test_loop_survives_exception_in_check(monkeypatch, tmp_path):
    wd = watchdog.Watchdog(tmp_path / "hb")
    checks = []
    sleeps = []

    def check():
        checks.append(1)
        raise RuntimeError("kaputt")

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise Stop

    wd.check = check
    monkeypatch.setattr(watchdog.time, "sleep", sleep)
    with pytest.raises(Stop):
        wd._loop()
    assert checks == [1] and len(sleeps) == 2
