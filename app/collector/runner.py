"""Der Takt des Sammlers: alle Quellen reihum, jede für sich abgesichert.

Der gesamte Terminplan steht in der Datenbank (`source_state`), ein Neustart
zu jeder Uhrzeit verhält sich daher richtig.
"""
import logging
import random
import time
from datetime import datetime, timedelta

from . import clock, config, health, presence
from .sources.base import FetchResult

log = logging.getLogger(__name__)

TICK_SECONDS = 30
SEARCH_PAUSE = (2, 6)
INTERVAL_JITTER = 0.3


class Runner:
    def __init__(self, store, sources: dict, config_cache, *,
                 now_fn=datetime.now, sleep_fn=time.sleep, rng=random,
                 heartbeat_fn=lambda: None):
        self.store = store
        self.sources = sources
        self.config_cache = config_cache
        self.now_fn = now_fn
        self.sleep_fn = sleep_fn
        self.rng = rng
        self.heartbeat_fn = heartbeat_fn

    def _beat(self) -> None:
        try:
            self.heartbeat_fn()
        except Exception:
            log.exception("Herzschlag fehlgeschlagen")

    def _housekeeping_sleep(self, seconds: float) -> None:
        self._beat()
        self.sleep_fn(seconds)

    def tick(self) -> None:
        self._beat()
        for name in self.sources:
            try:
                self._tick_source(name)
            except Exception:
                log.exception("[%s] Fehler im Takt, die anderen Quellen laufen weiter", name)
        now = self.now_fn()
        try:
            health.send_alerts(self.store, now)
        except Exception:
            log.exception("Fehler beim Senden der Alarme")
        try:
            self.store.prune(now)
        except Exception:
            log.exception("Fehler beim Aufräumen")

    def _tick_source(self, name: str) -> None:
        now = self.now_fn()
        cfg, err = self.config_cache.load(name)
        health.set_config_problem(self.store, name, err, now)
        s = config.settings(cfg, name)
        health.sync_searches(self.store, name, [x["name"] for x in s["searches"]])
        state = self.store.get_state(name)
        if clock.in_quiet_hours(now, s["quiet"]):
            module = self.sources[name]
            if (module.INVENTORY_MODE == "partial"
                    and clock.housekeeping_due(now, s["quiet"], s["hk_hour"],
                                               state["last_housekeeping_label"])):
                self._housekeeping(name, module, s, now)
        elif self._is_due(state["next_due_at"], now, s["interval"]):
            self.run_cycle(name, s)

    @staticmethod
    def _is_due(next_due_at: str | None, now: datetime, interval) -> bool:
        if next_due_at is None:
            return True
        due = datetime.fromisoformat(next_due_at)
        # Ein weit in der Zukunft liegender Termin ist Müll (Uhr, Config) -> fällig
        return due <= now or (due - now).total_seconds() > 2 * interval

    def _housekeeping(self, name, module, s, now) -> None:
        log.info("[%s] Nächtliche Prüfung beginnt", name)
        try:
            result = presence.run_housekeeping(
                self.store, name, module.check_alive, now, s["quiet"],
                sleep_fn=self._housekeeping_sleep)
            log.info("[%s] Nächtliche Prüfung: %d geprüft, %d verschwunden%s", name,
                     result.checked, len(result.gone_ids),
                     "" if result.reliable else f" (unzuverlässig: {result.reason})")
        except Exception:
            log.exception("[%s] Nächtliche Prüfung fehlgeschlagen", name)
        finally:
            # Auch bei Fehler/unzuverlässigem Ergebnis: ein Versuch pro Nacht
            self.store.set_state(name, last_housekeeping_label=clock.night_label(now, s["quiet"]))

    def run_cycle(self, name: str, s: dict) -> None:
        module = self.sources[name]
        results = []
        try:
            for i, search in enumerate(s["searches"]):
                if i:
                    self.sleep_fn(self.rng.uniform(*SEARCH_PAUSE))
                results.append(self._run_search(name, module, search, s))
                self._beat()
            if module.INVENTORY_MODE == "complete":
                presence.apply_complete_cycle(
                    self.store, name, results, self.now_fn(),
                    check_alive=getattr(module, "check_alive", None),
                    sleep_fn=self.sleep_fn)
        finally:
            # Auch bei Fehlern einplanen, sonst wird die Quelle alle 30 s abgerufen
            end = self.now_fn()
            factor = 1 + self.rng.uniform(-INTERVAL_JITTER, INTERVAL_JITTER)
            due = end + timedelta(seconds=s["interval"] * factor)
            self.store.set_state(name, next_due_at=due.isoformat())

    def _run_search(self, name, module, search, s) -> FetchResult:
        label = search["name"]
        started = self.now_fn()
        try:
            result = module.fetch(search)
        except Exception as exc:
            result = FetchResult.failed(repr(exc))
        finished = self.now_fn()
        outcome = result.outcome
        new = (self.store.upsert_listings(result.listings, started)
               if outcome == "ok" else 0)
        self.store.record_run(
            name, label, started, int((finished - started).total_seconds() * 1000),
            outcome, result.http_status, result.raw_count, len(result.listings),
            new, result.error)
        health.evaluate_fetch(self.store, name, label, finished, s["quiet"])
        if outcome == "ok":
            health.set_inventory_problem(self.store, name, label, result.notice, finished)
            log.info("[%s] [%s] %d/%d Inserate, %d neu", name, label,
                     len(result.listings), result.raw_count, new)
        else:
            log.warning("[%s] [%s] Abruf %s: %s", name, label, outcome,
                        result.error or f"HTTP {result.http_status}, keine Trefferseite")
        return result

    def run_forever(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Takt fehlgeschlagen")
            self.sleep_fn(TICK_SECONDS)
