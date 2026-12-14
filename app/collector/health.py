"""Gesundheit je Quelle: aus den aufgezeichneten Läufen werden offene und
geschlossene Störungen (Tabelle `problems`) je Suche, plus Alarm und Bericht."""
import logging
from datetime import datetime, timedelta

from .clock import active_minutes_between
from .store import Store

log = logging.getLogger(__name__)

FETCH_MAX_ACTIVE_MINUTES = 30
FETCH_MIN_ATTEMPTS = 3
ALERT_REPEAT_HOURS = 24

SUSPECT_DETAIL = "Antwort ohne erkennbare Trefferseite (HTTP 200, 0 Rohtreffer)"


def _open(store: Store, source: str, kind: str, subject: str, detail: str,
          now: datetime) -> None:
    if store.open_problem(source, kind, subject, detail, now):
        log.warning("[%s] Störung entstanden: %s%s: %s", source, kind,
                    f" „{subject}“" if subject else "", detail)


def _close(store: Store, source: str, kind: str, subject: str) -> None:
    if store.close_problem(source, kind, subject):
        log.info("[%s] Störung beendet: %s%s", source, kind,
                 f" „{subject}“" if subject else "")


def evaluate_fetch(store: Store, source: str, search_name: str,
                   now: datetime, quiet: tuple[int, int]) -> None:
    """Nach jedem aufgezeichneten Lauf aufrufen."""
    last = store.last_run(source, search_name)
    if last is None:
        return
    if last["outcome"] == "ok":
        _close(store, source, "fetch", search_name)
        return
    baseline_run = store.last_ok_run(source, search_name)
    extra = 0
    if baseline_run is None:
        # nie ok gewesen: der erste Lauf ist selbst ein Versuch
        baseline_run = store.first_run(source, search_name)
        extra = 1
    baseline = datetime.fromisoformat(baseline_run["started_at"])
    attempts = store.runs_since(source, search_name, baseline) + extra
    if (active_minutes_between(baseline, now, quiet) > FETCH_MAX_ACTIVE_MINUTES
            and attempts >= FETCH_MIN_ATTEMPTS):
        detail = (SUSPECT_DETAIL if last["outcome"] == "suspect"
                  else last["error"] or "Abruf fehlgeschlagen")
        _open(store, source, "fetch", search_name, detail, now)


def sync_searches(store: Store, source: str, search_names: list[str]) -> None:
    for p in store.problems(source):
        if p["subject"] in search_names:
            continue
        # housekeeping mit Suchnamen = Bestandsabgleich; Subject "" (Nachtlauf) bleibt
        if p["kind"] == "fetch" or (p["kind"] == "housekeeping" and p["subject"]):
            _close(store, source, p["kind"], p["subject"])


def set_inventory_problem(store: Store, source: str, search_name: str,
                          notice: str | None, now: datetime) -> None:
    """Bestandsabgleich einer Suche: Text = gestört, "" = in Ordnung, None = unverändert."""
    if notice is None:
        return
    if notice:
        _open(store, source, "housekeeping", search_name,
              f"Bestandsabgleich: {notice}", now)
    else:
        _close(store, source, "housekeeping", search_name)


def set_config_problem(store: Store, source: str, error: str | None,
                       now: datetime) -> None:
    if error is None:
        _close(store, source, "config", "")
    else:
        _open(store, source, "config", "", f"Config ungültig: {error}", now)


def alert(text: str) -> None:
    """Zurückgestellter Alarmkanal: bis dahin nur ein Logeintrag."""
    log.warning("[ALARM] %s", text)


def send_alerts(store: Store, now: datetime) -> int:
    limit = now - timedelta(hours=ALERT_REPEAT_HOURS)
    sent = 0
    for p in store.problems():
        if (p["last_alert_at"] is not None
                and datetime.fromisoformat(p["last_alert_at"]) > limit):
            continue
        subject = f" „{p['subject']}“" if p["subject"] else ""
        alert(f"[{p['source']}] {p['kind']}{subject}: {p['detail']} "
              f"(seit {p['since']})")
        store.mark_alerted(p["source"], p["kind"], p["subject"], now)
        sent += 1
    return sent


STALE_MIN_ACTIVE_MINUTES = 30
STALE_INTERVALS = 3


def _stale_threshold(interval_seconds: float) -> float:
    return max(STALE_INTERVALS * interval_seconds / 60.0, STALE_MIN_ACTIVE_MINUTES)


def _stale_problem(minutes: float) -> dict:
    return {"kind": "fetch", "subject": "", "since": None,
            "detail": f"Seit {int(minutes)} Minuten kein Abruf"}


def report(store: Store, searches_by_source: dict[str, list[str]],
           now: datetime | None = None, settings: dict[str, dict] | None = None,
           heartbeat_at: datetime | None = None) -> dict:
    """`now` + `settings` ({quelle: {"interval", "quiet"}}) schalten die
    Frische-Prüfung ein; sie wird hier aus dem letzten Lauf berechnet und
    braucht keinen laufenden Sammler. Eine Suche ohne jeden Lauf gilt nur als
    gestört, wenn der Herzschlag des Sammlers (`heartbeat_at`) älter als die
    Schwelle ist; ohne Herzschlag-Angabe lässt sich das nicht sagen."""
    result = {}
    for source, names in searches_by_source.items():
        problems = [{k: p[k] for k in ("kind", "subject", "since", "detail")}
                    for p in store.problems(source)]
        if not names:
            problems.append({"kind": "config", "subject": "", "since": None,
                             "detail": "Keine Suche konfiguriert"})
        src_settings = (settings or {}).get(source)
        searches = []
        for name in names:
            last = store.last_run(source, name)
            ok = store.last_ok_run(source, name)
            searches.append({
                "name": name,
                "last_run_at": last["started_at"] if last else None,
                "last_outcome": last["outcome"] if last else None,
                "last_ok_at": ok["started_at"] if ok else None,
                "last_raw_count": last["raw_count"] if last else None,
                "last_error": last["error"] if last else None,
            })
            if now is None or src_settings is None:
                continue
            reference = (datetime.fromisoformat(last["started_at"]) if last
                         else heartbeat_at)
            if reference is None:
                continue
            idle = active_minutes_between(reference, now, src_settings["quiet"])
            if idle > _stale_threshold(src_settings["interval"]):
                stale = _stale_problem(idle)
                stale["subject"] = name
                problems.append(stale)
        result[source] = {"healthy": not problems, "problems": problems,
                          "searches": searches}
    return result
