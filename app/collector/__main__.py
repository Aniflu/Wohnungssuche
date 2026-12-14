"""Einstiegspunkt des Sammlers: python -m collector"""
import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler

from .config import DATA_DIR, DB_FILE, HEARTBEAT_FILE, LOG_FILE, ConfigCache
from .migrate import migrate_legacy
from .runner import Runner
from .sources import SOURCES
from .store import Store
from .watchdog import Watchdog

log = logging.getLogger(__name__)


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    for handler in (RotatingFileHandler(LOG_FILE, maxBytes=5_000_000,
                                        backupCount=3, encoding="utf-8"),
                    logging.StreamHandler()):
        handler.setFormatter(formatter)
        root.addHandler(handler)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    setup_logging()
    log.info("Sammler gestartet (Quellen: %s, Daten: %s)", ", ".join(SOURCES), DATA_DIR)
    wd = Watchdog(HEARTBEAT_FILE)
    wd.start()
    store = Store(DB_FILE)
    migrate_legacy(store, DATA_DIR, datetime.now())
    Runner(store, SOURCES, ConfigCache(DATA_DIR),
           heartbeat_fn=wd.beat).run_forever()


if __name__ == "__main__":
    main()
