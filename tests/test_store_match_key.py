import sqlite3
from datetime import datetime
from collector.store import Store
from conftest import listing

T0 = datetime(2026, 12, 14, 12, 0)
HOWOGE_URL = "https://www.howoge.de/immobiliensuche/wohnungssuche/detail/1770-24031-134.html"

def key(store, lid):
    return store._conn.execute("SELECT match_key FROM listings WHERE id=?", (lid,)).fetchone()[0]

def test_upsert_sets_and_updates_match_key(store):
    store.upsert_listings([listing(id="howoge-1", source="howoge", url=HOWOGE_URL)], T0)
    assert key(store, "howoge-1") == "howoge.de/1770-24031-134"
    store.upsert_listings([listing(id="howoge-1", source="howoge", url="")], T0)
    assert key(store, "howoge-1") == "howoge-1"

def test_import_listing_sets_match_key(store):
    store.import_listing({**listing(id="howoge-2", source="howoge", url=HOWOGE_URL),
                          "first_seen_at": T0.isoformat(), "last_seen_at": T0.isoformat()})
    assert key(store, "howoge-2") == "howoge.de/1770-24031-134"

def old_db(path):
    """Datenbank im Stand vor diesem Plan: Tabelle listings ohne match_key."""
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE listings (id TEXT PRIMARY KEY, source TEXT NOT NULL, "
              "title TEXT NOT NULL DEFAULT '', price TEXT NOT NULL DEFAULT '', "
              "location TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '', "
              "url TEXT NOT NULL DEFAULT '', image TEXT NOT NULL DEFAULT '', "
              "search_name TEXT NOT NULL DEFAULT '', first_seen_at TEXT NOT NULL, "
              "last_seen_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', "
              "gone_at TEXT, seen_at TEXT, hidden_at TEXT, "
              "missed_runs INTEGER NOT NULL DEFAULT 0)")
    c.execute("INSERT INTO listings (id, source, url, first_seen_at, last_seen_at) "
              "VALUES ('howoge-9', 'howoge', ?, 'x', 'x'), ('77', 'kleinanzeigen', 'https://k.de/a/77', 'x', 'x')",
              (HOWOGE_URL,))
    c.commit(); c.close()

def test_old_database_gets_column_and_backfill(tmp_path):
    old_db(tmp_path / "t.db")
    s = Store(tmp_path / "t.db")
    assert key(s, "howoge-9") == "howoge.de/1770-24031-134" and key(s, "77") == "77"
    s.close()

def test_two_stores_on_old_database(tmp_path):          # Review Focus 1
    old_db(tmp_path / "t.db")
    a = Store(tmp_path / "t.db"); b = Store(tmp_path / "t.db")
    assert key(b, "77") == "77"
    a.close(); b.close()
    Store(tmp_path / "t.db").close()                     # drittes Öffnen: nichts zu tun
