"""SQLite-Store des Collectors: eine Verbindung pro Store, jede öffentliche
Methode ist genau eine Transaktion. Zeitstempel sind naive ISO-Strings."""
import logging
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from collector.matching import match_key

log = logging.getLogger(__name__)

TEXT_FIELDS = ("title", "price", "location", "description", "url", "image",
               "search_name")
MISSED_RUNS_UNTIL_GONE = 2
STATE_FIELDS = ("next_due_at", "last_housekeeping_label")
RUN_RETENTION = timedelta(days=14)
GONE_RETENTION = timedelta(days=30)
WAL_RETRIES = 10
WAL_RETRY_PAUSE = 0.5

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
    missed_runs INTEGER NOT NULL DEFAULT 0,
    match_key TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_listings_source_status ON listings (source, status);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    search_name TEXT NOT NULL,
    started_at TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('ok', 'suspect', 'error')),
    http_status INTEGER,
    raw_count INTEGER NOT NULL,
    kept_count INTEGER NOT NULL,
    new_count INTEGER NOT NULL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_search ON runs (source, search_name, started_at);
CREATE TABLE IF NOT EXISTS source_state (
    source TEXT PRIMARY KEY,
    next_due_at TEXT,
    last_housekeeping_label TEXT
);
CREATE TABLE IF NOT EXISTS problems (
    source TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('fetch', 'config', 'housekeeping')),
    subject TEXT NOT NULL DEFAULT '',
    since TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    last_alert_at TEXT,
    PRIMARY KEY (source, kind, subject)
);
"""


class Store:
    def __init__(self, path: str | Path, sleep_fn=time.sleep):
        # isolation_level=None: Transaktionen steuern wir selbst (_tx)
        self._conn = sqlite3.connect(str(path), isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        # busy_timeout zuerst: beim Containerstart öffnen zwei Prozesse
        # gleichzeitig, der WAL-Wechsel muss dann warten statt zu scheitern
        self._conn.execute("PRAGMA busy_timeout=5000")
        # Beim Containerstart kann der WAL-Wechsel trotzdem 'database is locked'
        # melden: bis zu WAL_RETRIES-mal mit kurzer Pause wiederholen
        for attempt in range(WAL_RETRIES + 1):
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or attempt == WAL_RETRIES:
                    raise
                log.warning("Datenbank gesperrt beim WAL-Wechsel, neuer Versuch %d/%d",
                            attempt + 1, WAL_RETRIES)
                sleep_fn(WAL_RETRY_PAUSE)
        with self._tx() as c:
            # Eine Stelle für alle Tabellen, damit spätere Tasks sie erweitern
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    c.execute(statement)
            # Spalte, Index und Nachtrag erst nach SCHEMA: eine alte Datenbank
            # hat die Spalte noch nicht. Innerhalb von BEGIN IMMEDIATE wartet
            # ein zweiter Prozess und sieht die Spalte danach schon.
            columns = [r["name"] for r in c.execute("PRAGMA table_info(listings)")]
            if "match_key" not in columns:
                c.execute("ALTER TABLE listings ADD COLUMN match_key "
                          "TEXT NOT NULL DEFAULT ''")
            c.execute("CREATE INDEX IF NOT EXISTS idx_listings_match_key "
                      "ON listings (match_key)")
            for row in c.execute("SELECT id, url FROM listings "
                                 "WHERE match_key = ''").fetchall():
                c.execute("UPDATE listings SET match_key = ? WHERE id = ?",
                          (match_key(row["id"], row["url"]), row["id"]))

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
                        "match_key=:match_key, last_seen_at=:now, "
                        "status='active', gone_at=NULL, missed_runs=0 "
                        "WHERE id=:id",
                        {**values, "now": stamp, "id": item["id"],
                         "match_key": match_key(item["id"], values["url"])})
                else:
                    key = match_key(item["id"], values["url"])
                    # Neue Zeile erbt hidden/seen der Gruppe, sonst käme die
                    # Wohnung zurück, sobald die versteckte Zeile gelöscht wird
                    hidden_at, seen_at = c.execute(
                        "SELECT MAX(hidden_at), MAX(seen_at) FROM listings "
                        "WHERE match_key = ?", (key,)).fetchone()
                    c.execute(
                        "INSERT INTO listings (id, source, title, price, "
                        "location, description, url, image, search_name, "
                        "match_key, first_seen_at, last_seen_at, hidden_at, "
                        "seen_at) VALUES (:id, :source, :title, :price, "
                        ":location, :description, :url, :image, :search_name, "
                        ":match_key, :now, :now, :hidden_at, :seen_at)",
                        {**values, "id": item["id"],
                         "source": item["source"], "now": stamp,
                         "match_key": key, "hidden_at": hidden_at,
                         "seen_at": seen_at})
                    new_count += 1
        return new_count

    def import_listing(self, row: dict) -> None:
        """Einmaliger Altdaten-Import: Zeitstempel kommen explizit von außen,
        eine vorhandene ID bleibt unangetastet."""
        values = {f: row.get(f) or "" for f in TEXT_FIELDS}
        with self._tx() as c:
            c.execute(
                "INSERT OR IGNORE INTO listings (id, source, title, price, "
                "location, description, url, image, search_name, match_key, "
                "first_seen_at, last_seen_at, status, seen_at, missed_runs) "
                "VALUES (:id, :source, :title, :price, :location, "
                ":description, :url, :image, :search_name, :match_key, "
                ":first_seen_at, :last_seen_at, 'active', :seen_at, 0)",
                {**values, "id": row["id"], "source": row["source"],
                 "match_key": match_key(row["id"], values["url"]),
                 "first_seen_at": row["first_seen_at"],
                 "last_seen_at": row["last_seen_at"],
                 "seen_at": row.get("seen_at")})

    def mark_missing(self, source: str, present_ids: set[str], now: datetime,
                     keep_fn=None) -> list[str]:
        """Zählt fehlende Inserate hoch; ab der Schwelle gilt eines als weg.

        `keep_fn(row)` (optional) wird für Inserate an der Schwelle gefragt und
        läuft bewusst außerhalb jeder Transaktion (kann Netzwerk sein, das
        Dashboard teilt sich die Datei). True: Inserat bleibt, Zähler auf 0.
        None: nicht geprüft, Zeile bleibt unverändert an der Schwelle.
        Geschrieben wird nur, wenn die Zeile seither unverändert ist.
        """
        with self._tx() as c:
            rows = c.execute(
                "SELECT id, url, source, missed_runs, last_seen_at FROM listings "
                "WHERE source = ? AND status = 'active'", (source,)).fetchall()
        missing = [dict(r) for r in rows if r["id"] not in present_ids]
        at_threshold = {r["id"]: (keep_fn(r) if keep_fn else False)
                        for r in missing
                        if r["missed_runs"] + 1 >= MISSED_RUNS_UNTIL_GONE}
        gone = []
        with self._tx() as c:
            for row in missing:
                missed = row["missed_runs"] + 1
                if at_threshold.get(row["id"], False) is None:
                    continue
                if row["id"] in at_threshold and at_threshold[row["id"]]:
                    sql, args = "UPDATE listings SET missed_runs=0", ()
                    log.info("[%s] Inserat fehlt in der Suche, Einzelseite noch "
                             "erreichbar – bleibt: %s", source, row["id"])
                elif row["id"] in at_threshold:
                    sql, args = "UPDATE listings SET missed_runs=?, status='gone', gone_at=?", (missed, now.isoformat())
                else:
                    sql, args = "UPDATE listings SET missed_runs=?", (missed,)
                cur = c.execute(sql + " WHERE id=? AND status='active' AND missed_runs=? "
                                "AND last_seen_at=?",
                                (*args, row["id"], row["missed_runs"],
                                 row["last_seen_at"]))
                if cur.rowcount and at_threshold.get(row["id"]) is False:
                    gone.append(row["id"])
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
        """Eine Zeile je Wohnung (match_key): Gruppe sichtbar, wenn mindestens
        eine Zeile aktiv und keine versteckt ist."""
        with self._tx() as c:
            rows = c.execute("SELECT * FROM listings").fetchall()
        groups: dict[str, list[sqlite3.Row]] = {}
        for r in rows:
            groups.setdefault(r["match_key"], []).append(r)
        result = []
        for group in groups.values():
            active = [r for r in group if r["status"] == "active"]
            if not active or any(r["hidden_at"] for r in group):
                continue
            # Direkte Quelle vor dem Portal, dann ältester Fund, dann id
            shown = min(active, key=lambda r: (r["source"] == "inberlinwohnen",
                                               r["first_seen_at"], r["id"]))
            item = {f: shown[f] for f in ("id", "source", *TEXT_FIELDS)}
            item["found_at"] = min(r["first_seen_at"] for r in group)
            item["is_new"] = all(r["seen_at"] is None for r in group)
            result.append(item)
        result.sort(key=lambda i: i["id"])
        result.sort(key=lambda i: i["found_at"], reverse=True)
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
            cur = c.execute(
                "UPDATE listings SET hidden_at=? WHERE match_key = "
                "(SELECT match_key FROM listings WHERE id=?)",
                (now.isoformat(), listing_id))
            return cur.rowcount > 0

    def is_empty(self) -> bool:
        with self._tx() as c:
            return c.execute("SELECT 1 FROM listings LIMIT 1").fetchone() is None

    # --- Läufe ---

    def record_run(self, source: str, search_name: str, started_at: datetime,
                   duration_ms: int, outcome: str, http_status: int | None,
                   raw_count: int, kept_count: int, new_count: int,
                   error: str | None) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO runs (source, search_name, started_at, "
                "duration_ms, outcome, http_status, raw_count, kept_count, "
                "new_count, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (source, search_name, started_at.isoformat(), duration_ms,
                 outcome, http_status, raw_count, kept_count, new_count,
                 error))

    def _run(self, source: str, search_name: str, where: str,
             order: str) -> dict | None:
        with self._tx() as c:
            row = c.execute(
                f"SELECT * FROM runs WHERE source = ? AND search_name = ?{where} "
                f"ORDER BY started_at {order}, id {order} LIMIT 1",
                (source, search_name)).fetchone()
        return dict(row) if row else None

    def last_run(self, source: str, search_name: str) -> dict | None:
        return self._run(source, search_name, "", "DESC")

    def last_ok_run(self, source: str, search_name: str) -> dict | None:
        return self._run(source, search_name, " AND outcome = 'ok'", "DESC")

    def first_run(self, source: str, search_name: str) -> dict | None:
        return self._run(source, search_name, "", "ASC")

    def runs_since(self, source: str, search_name: str, since: datetime) -> int:
        with self._tx() as c:
            return c.execute(
                "SELECT COUNT(*) FROM runs WHERE source = ? AND search_name = ? "
                "AND started_at > ?",
                (source, search_name, since.isoformat())).fetchone()[0]

    # --- Quellen-Zustand ---

    def get_state(self, source: str) -> dict:
        with self._tx() as c:
            row = c.execute("SELECT * FROM source_state WHERE source = ?",
                            (source,)).fetchone()
        return {f: (row[f] if row else None) for f in STATE_FIELDS}

    def set_state(self, source: str, **fields) -> None:
        unknown = set(fields) - set(STATE_FIELDS)
        if unknown:
            raise ValueError(f"Unbekannte Zustandsfelder: {sorted(unknown)}")
        with self._tx() as c:
            c.execute("INSERT OR IGNORE INTO source_state (source) VALUES (?)",
                      (source,))
            for name, value in fields.items():
                c.execute(f"UPDATE source_state SET {name} = ? WHERE source = ?",
                          (value, source))

    # --- Probleme ---

    def open_problem(self, source: str, kind: str, subject: str,
                     detail: str, now: datetime) -> bool:
        with self._tx() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO problems (source, kind, subject, since, "
                "detail) VALUES (?, ?, ?, ?, ?)",
                (source, kind, subject, now.isoformat(), detail))
            if cur.rowcount:
                return True
            c.execute("UPDATE problems SET detail = ? WHERE source = ? "
                      "AND kind = ? AND subject = ?",
                      (detail, source, kind, subject))
            return False

    def close_problem(self, source: str, kind: str, subject: str) -> bool:
        with self._tx() as c:
            cur = c.execute("DELETE FROM problems WHERE source = ? "
                            "AND kind = ? AND subject = ?",
                            (source, kind, subject))
            return cur.rowcount > 0

    def problems(self, source: str | None = None) -> list[dict]:
        query = ("SELECT source, kind, subject, since, detail, last_alert_at "
                 "FROM problems")
        params: tuple = ()
        if source is not None:
            query += " WHERE source = ?"
            params = (source,)
        with self._tx() as c:
            rows = c.execute(query + " ORDER BY since, source, kind, subject",
                             params).fetchall()
        return [dict(r) for r in rows]

    def mark_alerted(self, source: str, kind: str, subject: str,
                     now: datetime) -> None:
        with self._tx() as c:
            c.execute("UPDATE problems SET last_alert_at = ? WHERE source = ? "
                      "AND kind = ? AND subject = ?",
                      (now.isoformat(), source, kind, subject))

    # --- Aufräumen ---

    def prune(self, now: datetime) -> tuple[int, int]:
        with self._tx() as c:
            runs = c.execute("DELETE FROM runs WHERE started_at < ?",
                             ((now - RUN_RETENTION).isoformat(),)).rowcount
            gone = c.execute(
                "DELETE FROM listings WHERE status = 'gone' "
                "AND gone_at < ?", ((now - GONE_RETENTION).isoformat(),)).rowcount
        return runs, gone
