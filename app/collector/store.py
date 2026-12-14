"""SQLite-Store des Collectors: eine Verbindung pro Store, jede öffentliche
Methode ist genau eine Transaktion. Zeitstempel sind naive ISO-Strings."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

TEXT_FIELDS = ("title", "price", "location", "description", "url", "image",
               "search_name")
MISSED_RUNS_UNTIL_GONE = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    price TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    image TEXT NOT NULL DEFAULT '',
    search_name TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'gone')),
    gone_at TEXT,
    seen_at TEXT,
    hidden_at TEXT,
    missed_runs INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_listings_source_status ON listings (source, status);
"""


class Store:
    def __init__(self, path: str | Path):
        # isolation_level=None: Transaktionen steuern wir selbst (_tx)
        self._conn = sqlite3.connect(str(path), isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        with self._tx() as c:
            # Eine Stelle für alle Tabellen, damit spätere Tasks sie erweitern
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    c.execute(statement)

    @contextmanager
    def _tx(self):
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")

    def close(self) -> None:
        self._conn.close()

    # --- Listings ---

    def upsert_listings(self, listings: list[dict], now: datetime) -> int:
        stamp = now.isoformat()
        new_count = 0
        done: set[str] = set()
        with self._tx() as c:
            for item in listings:
                if item["id"] in done:  # Duplikat im selben Aufruf: erster gewinnt
                    continue
                done.add(item["id"])
                values = {f: item.get(f) or "" for f in TEXT_FIELDS}
                exists = c.execute("SELECT 1 FROM listings WHERE id = ?",
                                   (item["id"],)).fetchone()
                if exists:
                    c.execute(
                        "UPDATE listings SET title=:title, price=:price, "
                        "location=:location, description=:description, "
                        "url=:url, image=:image, search_name=:search_name, "
                        "last_seen_at=:now, "
                        "status='active', gone_at=NULL, missed_runs=0 "
                        "WHERE id=:id",
                        {**values, "now": stamp, "id": item["id"]})
                else:
                    c.execute(
                        "INSERT INTO listings (id, source, title, price, "
                        "location, description, url, image, search_name, "
                        "first_seen_at, last_seen_at) VALUES (:id, :source, "
                        ":title, :price, :location, :description, :url, "
                        ":image, :search_name, :now, :now)",
                        {**values, "id": item["id"],
                         "source": item["source"], "now": stamp})
                    new_count += 1
        return new_count

    def mark_missing(self, source: str, present_ids: set[str],
                     now: datetime) -> list[str]:
        gone = []
        with self._tx() as c:
            rows = c.execute(
                "SELECT id, missed_runs FROM listings "
                "WHERE source = ? AND status = 'active'", (source,)).fetchall()
            for row in rows:
                if row["id"] in present_ids:
                    continue
                missed = row["missed_runs"] + 1
                if missed >= MISSED_RUNS_UNTIL_GONE:
                    c.execute("UPDATE listings SET missed_runs=?, "
                              "status='gone', gone_at=? WHERE id=?",
                              (missed, now.isoformat(), row["id"]))
                    gone.append(row["id"])
                else:
                    c.execute("UPDATE listings SET missed_runs=? WHERE id=?",
                              (missed, row["id"]))
        return gone

    def mark_gone(self, ids: list[str], now: datetime) -> None:
        with self._tx() as c:
            c.executemany(
                "UPDATE listings SET status='gone', gone_at=? WHERE id=?",
                [(now.isoformat(), i) for i in ids])

    def active_listings(self, source: str) -> list[dict]:
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM listings WHERE source = ? AND status = 'active' "
                "ORDER BY last_seen_at DESC", (source,)).fetchall()
        return [dict(r) for r in rows]

    def visible_listings(self) -> list[dict]:
        with self._tx() as c:
            rows = c.execute(
                "SELECT * FROM listings WHERE status = 'active' "
                "AND hidden_at IS NULL ORDER BY first_seen_at DESC").fetchall()
        result = []
        for r in rows:
            item = {f: r[f] for f in ("id", "source", *TEXT_FIELDS)}
            item["found_at"] = r["first_seen_at"]
            item["is_new"] = r["seen_at"] is None
            result.append(item)
        return result

    def mark_all_seen(self, now: datetime) -> int:
        with self._tx() as c:
            cur = c.execute(
                "UPDATE listings SET seen_at=? WHERE seen_at IS NULL "
                "AND status = 'active' AND hidden_at IS NULL",
                (now.isoformat(),))
            return cur.rowcount

    def hide(self, listing_id: str, now: datetime) -> bool:
        with self._tx() as c:
            cur = c.execute("UPDATE listings SET hidden_at=? WHERE id=?",
                            (now.isoformat(), listing_id))
            return cur.rowcount > 0

    def is_empty(self) -> bool:
        with self._tx() as c:
            return c.execute("SELECT 1 FROM listings LIMIT 1").fetchone() is None
