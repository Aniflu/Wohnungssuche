from datetime import datetime

from collector.clock import (
    active_minutes_between,
    housekeeping_due,
    in_quiet_hours,
    night_label,
)

Q = (22, 6)


def dt(day, h, m=0):
    return datetime(2026, 12, day, h, m)


def test_quiet_hours_wraps_midnight():
    assert in_quiet_hours(dt(14, 22), Q) and in_quiet_hours(dt(15, 5, 59), Q)
    assert not in_quiet_hours(dt(15, 6), Q) and not in_quiet_hours(dt(14, 21, 59), Q)


def test_active_minutes_skip_the_night():
    assert active_minutes_between(dt(14, 21, 30), dt(15, 6, 30), Q) == 60.0
    assert active_minutes_between(dt(14, 10), dt(14, 10, 45), Q) == 45.0
    assert active_minutes_between(dt(14, 10), dt(14, 9), Q) == 0.0


def test_night_label_is_the_evening_date():
    assert night_label(dt(14, 23), Q) == "2026-12-14"
    assert night_label(dt(15, 3), Q) == "2026-12-14"
    assert night_label(dt(15, 12), Q) is None


def test_housekeeping_due_once_per_night_and_survives_restart_at_3():
    assert not housekeeping_due(dt(14, 23), Q, 2, None)          # before hk_hour
    assert housekeeping_due(dt(15, 2), Q, 2, None)
    assert housekeeping_due(dt(15, 3, 30), Q, 2, "2026-12-13")   # restart at 3:30, not yet run
    assert not housekeeping_due(dt(15, 3, 30), Q, 2, "2026-12-14")
    assert not housekeeping_due(dt(15, 12), Q, 2, None)          # daytime
    assert not housekeeping_due(dt(15, 3), Q, 12, None)          # hk_hour outside window
    assert housekeeping_due(dt(14, 23, 30), Q, 23, None)         # hk_hour before midnight
