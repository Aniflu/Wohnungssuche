"""Wächter: beendet einen hängenden Sammler, damit Docker den Container neu startet.

Der Runner meldet über `beat()`, dass er lebt. Bleibt der Herzschlag länger als
`MAX_AGE_SECONDS` aus, beendet ein Hintergrund-Thread den Prozess. Die Datei
dient nur der Anzeige im Dashboard; geschützt wird über die Zeit im Speicher.
"""
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

MAX_AGE_SECONDS = 1800
CHECK_SECONDS = 30
EXIT_GRACE_SECONDS = 10


class Watchdog:
    def __init__(self, heartbeat_file: Path, max_age_seconds: float = MAX_AGE_SECONDS, *,
                 monotonic_fn=time.monotonic, now_fn=datetime.now, exit_fn=os._exit,
                 timer_factory=threading.Timer, shutdown_fn=logging.shutdown):
        self.heartbeat_file = Path(heartbeat_file)
        self.max_age_seconds = max_age_seconds
        self._monotonic = monotonic_fn
        self._now = now_fn
        self._exit = exit_fn
        self._timer_factory = timer_factory
        self._shutdown = shutdown_fn
        self._last_beat = monotonic_fn()
        self._write_failed = False

    def beat(self) -> None:
        self._last_beat = self._monotonic()
        try:
            self.heartbeat_file.write_text(self._now().isoformat())
            self._write_failed = False
        except OSError as exc:
            if not self._write_failed:
                log.warning("Herzschlag-Datei nicht beschreibbar: %s", exc)
            self._write_failed = True

    def age_seconds(self) -> float:
        return self._monotonic() - self._last_beat

    def expired(self) -> bool:
        return self.age_seconds() > self.max_age_seconds

    def check(self) -> bool:
        if not self.expired():
            return False
        # Ausstieg unabhängig vom Logging: hält der hängende Hauptthread eine
        # Handler-Sperre, würde log.error() blockieren. Der Timer beendet dann trotzdem.
        timer = self._timer_factory(EXIT_GRACE_SECONDS, self._exit, args=(1,))
        timer.daemon = True
        timer.start()
        log.error("[ALARM] Sammler ohne Herzschlag seit %d Minuten – "
                  "Prozess wird beendet, der Container startet neu",
                  int(self.age_seconds() // 60))
        self._shutdown()
        self._exit(1)
        return True

    def start(self) -> None:
        self.beat()
        threading.Thread(target=self._loop, daemon=True, name="watchdog").start()

    def _loop(self) -> None:
        while True:
            time.sleep(CHECK_SECONDS)
            try:
                self.check()
            except Exception:
                log.exception("Fehler im Wächter")


def read_heartbeat(heartbeat_file: Path, now: datetime) -> dict:
    """Für /api/health: Zeitpunkt, Alter und Lebenszeichen des Sammlers."""
    try:
        text = Path(heartbeat_file).read_text().strip()
        at = datetime.fromisoformat(text)
    except (OSError, ValueError):
        return {"heartbeat_at": None, "age_seconds": None, "alive": False}
    age = int((now - at).total_seconds())
    return {"heartbeat_at": text, "age_seconds": age,
            "alive": age <= MAX_AGE_SECONDS}
