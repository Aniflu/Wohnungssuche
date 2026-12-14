"""Reine Zeit-Helfer: Nachtruhe, aktive Minuten, Nacht-Label, Housekeeping.

`quiet` ist immer ein Tupel (Start-Stunde, End-Stunde); Start inklusive,
Ende exklusiv. Fenster über Mitternacht (z.B. (22, 6)) sind erlaubt,
Start == Ende bedeutet: nie Nachtruhe.
"""
from datetime import datetime, timedelta


def in_quiet_hours(now: datetime, quiet: tuple[int, int]) -> bool:
    start, end = quiet
    if start == end:
        return False
    if start < end:
        return start <= now.hour < end
    return now.hour >= start or now.hour < end


def _next_at_hour(moment: datetime, hour: int) -> datetime:
    """Nächster Zeitpunkt nach `moment`, an dem die Uhr `hour`:00 zeigt."""
    candidate = moment.replace(hour=hour, minute=0, second=0, microsecond=0)
    if candidate <= moment:
        candidate += timedelta(days=1)
    return candidate


def active_minutes_between(start: datetime, end: datetime,
                           quiet: tuple[int, int]) -> float:
    """Minuten zwischen start und end, die außerhalb der Nachtruhe liegen."""
    if end <= start:
        return 0.0
    if quiet[0] == quiet[1]:
        return (end - start).total_seconds() / 60.0
    total = 0.0
    cursor = start
    while cursor < end:
        if in_quiet_hours(cursor, quiet):
            cursor = min(_next_at_hour(cursor, quiet[1]), end)
        else:
            boundary = min(_next_at_hour(cursor, quiet[0]), end)
            total += (boundary - cursor).total_seconds() / 60.0
            cursor = boundary
    return total


def night_label(now: datetime, quiet: tuple[int, int]) -> str | None:
    """ISO-Datum des Kalendertags, an dem die laufende Nachtruhe begann."""
    if not in_quiet_hours(now, quiet):
        return None
    day = now.date() if now.hour >= quiet[0] else now.date() - timedelta(days=1)
    return day.isoformat()


def housekeeping_due(now: datetime, quiet: tuple[int, int], hk_hour: int,
                     last_label: str | None) -> bool:
    """Housekeeping ist fällig: in der Nachtruhe, ab hk_hour, einmal pro Nacht."""
    if not in_quiet_hours(now, quiet):
        return False
    start, end = quiet
    window = (end - start) % 24
    if (hk_hour - start) % 24 >= window:
        return False
    if (now.hour - start) % 24 < (hk_hour - start) % 24:
        return False
    return night_label(now, quiet) != last_label
