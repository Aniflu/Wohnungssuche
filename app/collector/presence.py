"""Anwesenheit: wann gilt ein gespeichertes Inserat als verschwunden?

Grundsatz: im Zweifel Daten behalten. Weder ein unvollständiger Zyklus noch
ein Housekeeping ohne verlässliche Kontrollanzeigen markiert etwas als weg.
Die neueste Kontrollanzeige wird vor dem Markieren noch einmal geprüft, damit
eine Sperre mitten im Lauf nicht zu falschen "weg"-Meldungen führt.
"""
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime

from .clock import active_minutes_between

log = logging.getLogger(__name__)

CONTROL_COUNT = 3
CONTROL_MAX_ACTIVE_MINUTES = 180
PAUSE_SECONDS = 3
MAX_UNKNOWN_IN_A_ROW = 5  # so viele Prüfungen in Folge ohne Antwort: vermutlich Sperre, Lauf abbrechen


MAX_GONE_SHARE = 0.3       # Bremse: mehr als dieser Anteil auf einmal weg -> Verdacht auf Sperre
MAX_PAGE_CHECKS_PER_CYCLE = 5  # Einzelseiten-Prüfungen je Zyklus; der Rest folgt im nächsten
MIN_GONE_FOR_BRAKE = 3     # ...aber nur ab dieser Anzahl (kleine Bestände dürfen schrumpfen)


def apply_complete_cycle(store, source: str, results: list, now: datetime,
                         check_alive=None, sleep_fn=time.sleep) -> list[str]:
    """Zählt einen Zyklus als "Inserat fehlt" nur, wenn jede Suche ok war.

    Mit `check_alive` wird ein Inserat an der Schwelle erst dann weg, wenn
    seine Einzelseite "gone" meldet (alive/unknown: im Zweifel behalten).
    """
    if any(r.outcome != "ok" for r in results):
        return []
    present: set[str] = set()
    for r in results:
        if r.present_ids is not None:
            present |= r.present_ids
        else:
            present |= {item["id"] for item in r.listings}
    keep_fn = None
    if check_alive is not None:
        checks = 0

        def keep_fn(row):
            nonlocal checks
            if checks >= MAX_PAGE_CHECKS_PER_CYCLE:
                return None  # über der Obergrenze: unberührt lassen, später prüfen
            if checks:
                sleep_fn(PAUSE_SECONDS)
            checks += 1
            return _status(check_alive, row) != "gone"
    gone = store.mark_missing(source, present, now, keep_fn=keep_fn)
    for listing_id in gone:
        log.info("[%s] Inserat verschwunden (Suchergebnisse): %s", source, listing_id)
    return gone


@dataclass
class HousekeepingResult:
    reliable: bool
    checked: int
    gone_ids: list[str] = field(default_factory=list)
    reason: str | None = None


def _status(check_alive, item: dict) -> str:
    try:
        return check_alive(item)
    except Exception as exc:  # Prüfung darf nie zum Löschen führen
        log.warning("[%s] Prüfung von %s fehlgeschlagen: %s", item["source"], item["id"], exc)
        return "unknown"


def _unreliable(store, source, checked, reason, now) -> HousekeepingResult:
    log.warning("[%s] Housekeeping unzuverlässig, nichts wird entfernt: %s",
                source, reason)
    store.open_problem(source, "housekeeping", "", reason, now)
    return HousekeepingResult(False, checked, [], reason)


def run_housekeeping(store, source: str, check_alive, now: datetime,
                     quiet: tuple[int, int],
                     sleep_fn=time.sleep) -> HousekeepingResult:
    active = store.active_listings(source)
    controls = [
        item for item in active
        if active_minutes_between(datetime.fromisoformat(item["last_seen_at"]),
                                  now, quiet) <= CONTROL_MAX_ACTIVE_MINUTES
    ]
    controls.sort(key=lambda item: item["last_seen_at"], reverse=True)
    controls = controls[:CONTROL_COUNT]
    if not controls:
        return _unreliable(store, source, 0, "keine Kontrollanzeige", now)

    checked = 0
    gone: list[str] = []

    def check(item: dict) -> str:
        nonlocal checked
        if checked:
            sleep_fn(PAUSE_SECONDS)
        checked += 1
        return _status(check_alive, item)

    for control in controls:
        status = check(control)
        if status != "alive":
            reason = f"Kontrollanzeige {control['id']} ist {status}"
            return _unreliable(store, source, checked, reason, now)

    control_ids = {c["id"] for c in controls}
    unknown_in_a_row = 0
    for item in active:
        if item["id"] in control_ids:
            continue
        status = check(item)
        unknown_in_a_row = unknown_in_a_row + 1 if status == "unknown" else 0
        if unknown_in_a_row >= MAX_UNKNOWN_IN_A_ROW:
            reason = f"{MAX_UNKNOWN_IN_A_ROW} Prüfungen in Folge ohne Antwort"
            return _unreliable(store, source, checked, reason, now)
        if status == "gone":
            gone.append(item["id"])

    if gone:
        # Sperre mitten im Lauf? Dann wäre alles danach fälschlich "gone".
        status = check(controls[0])
        if status != "alive":
            reason = (f"Kontrollanzeige {controls[0]['id']} ist bei der "
                      f"Wiederholungsprüfung am Ende {status}")
            return _unreliable(store, source, checked, reason, now)
        limit = max(MIN_GONE_FOR_BRAKE, int(MAX_GONE_SHARE * len(active)))
        reason = None
        if len(gone) > limit:
            # Bremse als Nachtdeckel: die am längsten nicht gesehenen zuerst,
            # der Rest wird in der nächsten Nacht erneut geprüft.
            last_seen = {item["id"]: item["last_seen_at"] for item in active}
            gone = sorted(gone, key=lambda i: (last_seen[i], i))
            reason = (f"Bremse: {limit} von {len(gone)} markiert, "
                      f"Rest folgt in der nächsten Nacht")
            gone = gone[:limit]
        store.mark_gone(gone, now)
        for listing_id in gone:
            log.info("[%s] Inserat verschwunden (Einzelprüfung): %s", source, listing_id)
        if reason:
            log.warning("[%s] %s", source, reason)
            store.open_problem(source, "housekeeping", "", reason, now)
            return HousekeepingResult(True, checked, gone, reason)
    store.close_problem(source, "housekeeping", "")
    return HousekeepingResult(True, checked, gone, None)
