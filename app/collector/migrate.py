"""Einmaliger Import der alten JSON-Listendateien in die Datenbank."""
import json
import logging
import os
from datetime import datetime
from pathlib import Path

from .store import TEXT_FIELDS

log = logging.getLogger(__name__)

LEGACY_FILES = ("listings.json", "howoge_listings.json")


def _convert(entry: dict, now: datetime) -> dict:
    source = entry.get("source") or "kleinanzeigen"
    listing_id = str(entry["id"])
    if source == "kleinanzeigen" and not listing_id.startswith("kleinanzeigen-"):
        listing_id = f"kleinanzeigen-{listing_id}"
    found_at = entry.get("found_at") or now.isoformat()
    row = {f: entry.get(f) for f in TEXT_FIELDS}
    row.update(id=listing_id, source=source, first_seen_at=found_at,
               last_seen_at=found_at,
               seen_at=None if entry.get("is_new") else found_at)
    return row


def _import_file(store, path: Path, now: datetime) -> int:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.error("[migration] %s ist nicht lesbar und bleibt unverändert: %s",
                  path.name, exc)
        return 0
    if not isinstance(data, list):
        log.error("[migration] %s enthält keine Liste und bleibt unverändert",
                  path.name)
        return 0
    imported = skipped = 0
    try:
        for entry in data:
            if not isinstance(entry, dict) or not entry.get("id"):
                skipped += 1
                continue
            store.import_listing(_convert(entry, now))
            imported += 1
    except Exception:
        log.exception("[migration] Import von %s abgebrochen, Datei bleibt unverändert",
                      path.name)
        return imported
    if skipped:
        log.warning("[migration] %s: %d Einträge übersprungen", path.name, skipped)
    try:
        os.replace(path, path.with_name(path.name + ".migrated"))
    except OSError as exc:
        log.error("[migration] %s konnte nicht umbenannt werden: %s", path.name, exc)
    log.info("[migration] %s: %d Inserate importiert", path.name, imported)
    return imported


def migrate_legacy(store, data_dir: Path, now: datetime) -> int | None:
    if not store.is_empty():
        return None
    total = 0
    for name in LEGACY_FILES:
        path = Path(data_dir) / name
        if path.exists():
            total += _import_file(store, path, now)
    log.info("[migration] %d Inserate aus den alten Dateien importiert", total)
    return total
