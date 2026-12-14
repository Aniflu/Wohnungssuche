# Quelle inberlinwohnen.de – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** inberlinwohnen.de als vierte Quelle in den Sammler aufnehmen und Wohnungen, die über zwei Quellen ankommen, im Dashboard zu einem Eintrag zusammenfassen.

**Architecture:** Ein neues Quellen-Modul liest die Livewire-Snapshots aus dem HTML des Wohnungsfinders (neueste zwei Seiten je Zyklus, einmal täglich alle). `FetchResult` bekommt ein optionales `present_ids`, damit „weg“ über die ID-Liste des Portals erkannt wird. Der Store bekommt eine Spalte `match_key`; `visible_listings()` fasst Zeilen mit gleichem Schlüssel zusammen.

**Tech Stack:** Python 3, `requests`, SQLite (`sqlite3`), Flask, pytest. Keine neuen Abhängigkeiten.

**Spec:** `docs/superpowers/specs/2026-12-14-inberlinwohnen-quelle-design.md`

## Global Constraints

- Arbeitszweig: `inberlinwohnen-quelle` (von `main`). Commit-Nachrichten englisch, Code-Kommentare und Log-Texte deutsch wie im Bestand.
- Tests laufen ohne Netzwerk: `python3 -m pytest -q` (pytest.ini setzt `pythonpath = app`). Vor jedem Commit zusätzlich `python3 -m py_compile app/collector/*.py app/collector/sources/*.py app/dashboard.py`.
- Quellen-Regeln aus dem Bestand: `fetch()` wirft nie; jeder Abruf mit frischem `requests.get()` (keine Session); kein eigener `Accept-Encoding`-Header.
- Die Verschwunden-Logik bleibt strikt je Quelle (`mark_missing(source, …)`); keine Quelle vergibt IDs einer anderen.
- HOWOGE, Gewobag und Kleinanzeigen ändern ihr Verhalten nicht; ihre bestehenden Tests bleiben unverändert grün.
- Feste Werte: `NAME = "inberlinwohnen"`, ID-Präfix `inberlinwohnen-`, URL `https://www.inberlinwohnen.de/wohnungsfinder/`, `PAGES_PER_CYCLE = 2`, `MAX_PAGES = 150`, `FULL_RETRY_SECONDS = 3600`, Timeout 30 s, Pause zwischen Seiten 1–2 s, Config-Datei `inberlinwohnen_config.json`.
- Abgleich-Schlüssel nur für die Domains `gewobag.de` und `howoge.de`.

## Review Focus

1. **Zwei Prozesse rüsten gleichzeitig nach:** Sammler und Dashboard öffnen beim Containerstart dieselbe alte Datenbank. Erwartet: beide starten, keine „duplicate column name“-Ausnahme. → Test in Task 1.
2. **Livewire verpackt `item` anders als gesehen** (einelementige Liste statt Objekt, wie Fredy es abfängt). Erwartet: Wohnung wird trotzdem gelesen. → Test in Task 4.
3. **HTML-Entities im Snapshot** (`&quot;`, `&amp;` im Titel, `%2F` und Umlaute im Link). Erwartet: Titel und Link kommen unverändert lesbar an. → Test in Task 4.
4. **Zahlen in fremdem Format** (`rooms` als `"2,5"`, Zahl oder `None`; `rentGross` als Zahl, `"1.221,97"` oder fehlend; Bezirk mit Leerzeichen am Ende). Erwartet: Filter greifen richtig, Unlesbares wird behalten. → Tests in Task 4.
5. **Bestand ändert sich während des vollen Laufs** (neue Wohnung verschiebt die Seiten, eine Wohnung erscheint zweimal). Erwartet: jede Wohnung einmal im Ergebnis, Lauf bleibt ok. → Test in Task 5.

---

### Task 1: Abgleich-Schlüssel und Store-Spalte

**Files:**
- Create: `app/collector/matching.py`
- Modify: `app/collector/store.py` (SCHEMA, `Store.__init__`, `upsert_listings`, `import_listing`)
- Test: `tests/test_matching.py`, `tests/test_store_match_key.py`

**Interfaces:**
- Produces: `collector.matching.match_key(listing_id: str, url: str) -> str`; Spalte `listings.match_key TEXT NOT NULL DEFAULT ''`, nach jedem Öffnen des Stores für jede Zeile gefüllt.

- [ ] **Step 1: Zweig anlegen** – `git checkout -b inberlinwohnen-quelle`

- [ ] **Step 2: Tests für `match_key` schreiben** (`tests/test_matching.py`)

```python
import pytest
from collector.matching import match_key

@pytest.mark.parametrize("lid,url,expected", [
    ("howoge-10490", "https://www.howoge.de/immobiliensuche/wohnungssuche/detail/1770-24031-134.html", "howoge.de/1770-24031-134"),
    ("inberlinwohnen-25534", "https://www.howoge.de/wohnungen-gewerbe/wohnungssuche/detail/1770-24031-134.html?t=ibw", "howoge.de/1770-24031-134"),
    ("gewobag-1000-00186-0101-0140", "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/1000-00186-0101-0140/", "gewobag.de/1000-00186-0101-0140"),
    ("inberlinwohnen-1", "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/1000-00186-0101-0140", "gewobag.de/1000-00186-0101-0140"),
    ("inberlinwohnen-2", "https://GEWOBAG.de/x/ABC-1.HTML", "gewobag.de/abc-1"),
    # andere Domains: nie zusammenfassen
    ("inberlinwohnen-25533", "https://www.gesobau.de/?immo_ref=10-00919", "inberlinwohnen-25533"),
    ("inberlinwohnen-25536", "https://www.degewo.de/de/properties/W1300-42001-0195-0503.html", "inberlinwohnen-25536"),
    ("123456", "https://www.kleinanzeigen.de/s-anzeige/titel/123456-203-3491", "123456"),
    # kein Pfadsegment / kaputte URL / leer -> ID
    ("howoge-1", "https://www.howoge.de/", "howoge-1"),
    ("howoge-2", "", "howoge-2"),
    ("howoge-3", "kein link", "howoge-3"),
    ("x", "https://nothowoge.de/a/b", "x"),
])
def test_match_key(lid, url, expected):
    assert match_key(lid, url) == expected
```

- [ ] **Step 3: Test laufen lassen** – `python3 -m pytest tests/test_matching.py -q`, erwartet: FAIL (Modul fehlt).

- [ ] **Step 4: `match_key` in `app/collector/matching.py` schreiben.** Domain über `urllib.parse.urlsplit`, klein, führendes `www.` weg; exakter Vergleich mit `{"gewobag.de", "howoge.de"}`; letztes nicht leeres Pfadsegment, klein, ein abschließendes `.html` weg. Wirft nie.

- [ ] **Step 5: Test laufen lassen** – erwartet: PASS.

- [ ] **Step 6: Store-Tests schreiben** (`tests/test_store_match_key.py`)

```python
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
```

- [ ] **Step 7: Tests laufen lassen** – erwartet: FAIL (Spalte fehlt).

- [ ] **Step 8: Store anpassen.**
  - `SCHEMA`: Spalte `match_key TEXT NOT NULL DEFAULT ''` in `CREATE TABLE listings`. Den Index **nicht** in `SCHEMA` aufnehmen (auf einer alten Datenbank gäbe es die Spalte zu dem Zeitpunkt noch nicht).
  - `Store.__init__`, in derselben `_tx()`-Transaktion nach den SCHEMA-Anweisungen, in dieser Reihenfolge: (1) fehlt `match_key` laut `PRAGMA table_info(listings)`, dann `ALTER TABLE listings ADD COLUMN match_key TEXT NOT NULL DEFAULT ''`; (2) `CREATE INDEX IF NOT EXISTS idx_listings_match_key ON listings (match_key)`; (3) für alle Zeilen mit `match_key = ''` den Schlüssel aus `id`/`url` nachtragen. Die Prüfung liegt innerhalb von `BEGIN IMMEDIATE`, damit der zweite Prozess wartet und die Spalte dann schon sieht.
  - `upsert_listings` (INSERT und UPDATE) und `import_listing` schreiben `match_key(item["id"], url)`.

- [ ] **Step 9: Alle Tests laufen lassen** – `python3 -m pytest -q`, erwartet: alles PASS.

- [ ] **Step 10: Commit** – `git add app/collector/matching.py app/collector/store.py tests/test_matching.py tests/test_store_match_key.py && git commit -m "Add match key for listings found via two sources"`

---

### Task 2: Zusammenfassen beim Anzeigen

**Files:**
- Modify: `app/collector/store.py` (`visible_listings`, `hide`)
- Test: `tests/test_store_grouping.py`, `tests/test_dashboard.py` (ein Test dazu)

**Interfaces:**
- Consumes: Spalte `match_key` aus Task 1.
- Produces: `Store.visible_listings()` und `Store.hide(listing_id, now)` mit unveränderter Signatur und unveränderten Antwortfeldern (`id, source, title, price, location, description, url, image, search_name, found_at, is_new`), jetzt eine Zeile je `match_key`.

- [ ] **Step 1: Tests schreiben** (`tests/test_store_grouping.py`)

```python
from datetime import datetime, timedelta
from conftest import listing

T0 = datetime(2026, 12, 14, 12, 0)
DIRECT = "https://www.howoge.de/immobiliensuche/wohnungssuche/detail/1770-24031-134.html"
PORTAL = "https://www.howoge.de/wohnungen-gewerbe/wohnungssuche/detail/1770-24031-134.html?t=ibw"

def t(m): return T0 + timedelta(minutes=m)
def direct(**o): return listing(id="howoge-1", source="howoge", url=DIRECT, title="direkt", **o)
def portal(**o): return listing(id="inberlinwohnen-5", source="inberlinwohnen", url=PORTAL, title="portal", **o)

def test_two_sources_show_one_entry_preferring_the_direct_source(store):
    store.upsert_listings([portal()], t(0))
    store.upsert_listings([direct()], t(10))
    (item,) = store.visible_listings()
    assert item["id"] == "howoge-1" and item["title"] == "direkt"
    assert item["found_at"] == t(0).isoformat()          # ältester Fund der Gruppe

def test_net_portal_entry_stays_when_direct_row_is_gone(store):
    store.upsert_listings([direct()], t(0)); store.upsert_listings([portal()], t(1))
    store.mark_gone(["howoge-1"], t(5))
    (item,) = store.visible_listings()
    assert item["id"] == "inberlinwohnen-5"

def test_group_disappears_only_when_all_rows_are_gone(store):
    store.upsert_listings([direct()], t(0)); store.upsert_listings([portal()], t(1))
    store.mark_gone(["howoge-1", "inberlinwohnen-5"], t(5))
    assert store.visible_listings() == []

def test_seen_entry_is_not_new_again_when_second_source_reports_it(store):
    store.upsert_listings([direct()], t(0)); store.mark_all_seen(t(1))
    store.upsert_listings([portal()], t(2))
    (item,) = store.visible_listings()
    assert item["is_new"] is False

def test_hide_hides_the_whole_group_also_for_later_rows(store):
    store.upsert_listings([direct()], t(0))
    assert store.hide("howoge-1", t(1)) is True
    store.upsert_listings([portal()], t(2))              # zweite Quelle meldet später
    assert store.visible_listings() == []
    store.mark_gone(["howoge-1"], t(3))                  # versteckte Zeile weg: bleibt versteckt
    assert store.visible_listings() == []

def test_hide_via_portal_id_hides_direct_row_too(store):
    store.upsert_listings([direct()], t(0)); store.upsert_listings([portal()], t(1))
    store.hide("inberlinwohnen-5", t(2))
    assert store.visible_listings() == []

def test_unrelated_listings_are_not_grouped(store):
    store.upsert_listings([listing(id="1"), listing(id="2"),
                           listing(id="inberlinwohnen-7", source="inberlinwohnen",
                                   url="https://www.gesobau.de/?immo_ref=a"),
                           listing(id="inberlinwohnen-8", source="inberlinwohnen",
                                   url="https://www.gesobau.de/?immo_ref=b")], t(0))
    assert len(store.visible_listings()) == 4

def test_hide_unknown_id_returns_false(store):
    assert store.hide("gibt-es-nicht", t(0)) is False
```

In `tests/test_dashboard.py` einen Test `test_stats_count_flats_not_rows` ergänzen: mit dem vorhandenen `seed`-Helfer die beiden Zeilen `direct()`/`portal()` anlegen, dann `GET /api/stats` → `total == 1`, `new == 1`; `GET /api/listings` → eine Zeile.

- [ ] **Step 2: Tests laufen lassen** – erwartet: FAIL (zwei Einträge statt einem).

- [ ] **Step 3: `visible_listings` und `hide` umbauen.**
  - `visible_listings`: alle Zeilen lesen (auch `gone` und versteckte), in Python nach `match_key` gruppieren. Gruppe sichtbar, wenn mindestens eine Zeile `active` ist und keine Zeile `hidden_at` hat. Angezeigte Zeile: unter den aktiven zuerst die mit `source != "inberlinwohnen"`, bei Gleichstand ältestes `first_seen_at`, dann `id`. `found_at` = kleinstes `first_seen_at` der Gruppe; `is_new` = keine Zeile der Gruppe hat `seen_at`. Sortierung des Ergebnisses wie bisher: `found_at` absteigend, dann `id`.
  - `hide`: `hidden_at` für alle Zeilen setzen, deren `match_key` dem der Zeile `listing_id` entspricht; Rückgabe `True`, wenn mindestens eine Zeile betroffen war.

- [ ] **Step 4: Alle Tests laufen lassen** – `python3 -m pytest -q`, erwartet: PASS (insbesondere die bestehenden `test_store_listings.py` und `test_dashboard.py`).

- [ ] **Step 5: Commit** – `git commit -am "Show one entry per flat across sources"` (neue Testdatei vorher `git add`).

---

### Task 3: `present_ids` in der gemeinsamen Schnittstelle

**Files:**
- Modify: `app/collector/sources/base.py`, `app/collector/presence.py`
- Test: `tests/test_presence.py` (ergänzen)

**Interfaces:**
- Produces: `FetchResult(listings, raw_count, http_status, page_ok, error=None, present_ids: set[str] | None = None)`. `apply_complete_cycle` nimmt je Ergebnis `present_ids`, wenn nicht `None`, sonst die IDs aus `listings`.

- [ ] **Step 1: Tests ergänzen** (`tests/test_presence.py`)

```python
def test_present_ids_protect_listings_not_in_the_fetched_pages(store):
    store_howoge(store, "a", "b")
    r = FetchResult([listing(id="a", source="howoge")], 1, 200, True, present_ids={"a", "b"})
    assert apply_complete_cycle(store, "howoge", [r], t(1)) == []
    assert apply_complete_cycle(store, "howoge", [r], t(2)) == []

def test_id_leaving_present_ids_is_gone_after_two_cycles(store):
    store_howoge(store, "a", "b")
    r = FetchResult([listing(id="a", source="howoge"), listing(id="b", source="howoge")],
                    2, 200, True, present_ids={"a"})       # b steht auf der Seite, aber nicht in der ID-Liste
    assert apply_complete_cycle(store, "howoge", [r], t(1)) == []
    assert apply_complete_cycle(store, "howoge", [r], t(2)) == ["b"]

def test_empty_present_ids_is_not_treated_as_missing_field(store):
    store_howoge(store, "a")
    r = FetchResult([listing(id="a", source="howoge")], 1, 200, True, present_ids=set())
    apply_complete_cycle(store, "howoge", [r], t(1))
    assert apply_complete_cycle(store, "howoge", [r], t(2)) == ["a"]

def test_results_with_and_without_present_ids_are_united(store):
    store_howoge(store, "a", "b", "c")
    r1 = FetchResult([], 0, 200, True, present_ids={"a"})
    r2 = ok("b")
    apply_complete_cycle(store, "howoge", [r1, r2], t(1))
    assert apply_complete_cycle(store, "howoge", [r1, r2], t(2)) == ["c"]
```

- [ ] **Step 2: Laufen lassen** – erwartet: FAIL (`present_ids` unbekannt).
- [ ] **Step 3: Feld in `FetchResult` ergänzen (nach `error`, `failed()` bleibt), `apply_complete_cycle` anpassen** – Unterscheidung über `is not None`, nicht über Wahrheitswert.
- [ ] **Step 4: Alle Tests** – `python3 -m pytest -q`, erwartet: PASS.
- [ ] **Step 5: Commit** – `git commit -am "Let a source report its present ids separately from its listings"`

---

### Task 4: Portal-Seite lesen (Parser, Filter, Felder)

**Files:**
- Create: `app/collector/sources/inberlinwohnen.py` (Teil 1: ohne `fetch`)
- Create: `tests/fixtures/inberlinwohnen_page1.html`, `tests/fixtures/inberlinwohnen_no_livewire.html`
- Test: `tests/test_source_inberlinwohnen.py`

**Interfaces:**
- Produces:
  - `NAME = "inberlinwohnen"`, `INVENTORY_MODE = "complete"`, `URL`, `PREFIX = "inberlinwohnen-"`
  - `@dataclass Page`: `listings: list[dict]` (nach Filtern), `raw_count: int` (alle Wohnungs-Snapshots, lesbar oder nicht), `readable: int`, `item_ids: list[int] | None`, `per_page: int | None`
  - `parse_page(text: str, search: dict) -> Page` (wirft nie)
  - `page_ok(page: Page, page_no: int, total: int | None = None, per_page: int | None = None) -> bool` – `total`/`per_page` kommen beim Blättern von Seite 1; ohne sie gelten die Werte der Seite selbst.
  - `parse(text: str, search: dict) -> tuple[list, int, bool]` – Dreiergruppe der gemeinsamen Schnittstelle, wertet `text` als Seite 1.

- [ ] **Step 1: Echte Beispielseite aufnehmen.** Einmal `https://www.inberlinwohnen.de/wohnungsfinder/` abrufen (ein Request, Browser-User-Agent). Die Fixture `inberlinwohnen_page1.html` besteht nur aus `<html><body>` und je einem `<div wire:snapshot="…"></div>` für den Listen-Snapshot (der mit `itemIds`) und die zehn Wohnungs-Snapshots (die mit `item` samt `deeplink`), das Attribut **zeichengenau** wie in der echten Seite (HTML-escaped). Alles andere weglassen. In die erste Zeile der Testdatei einen Kommentar mit Aufnahmedatum und den zehn IDs. `inberlinwohnen_no_livewire.html`: eine kurze HTML-Seite ohne `wire:snapshot` (z. B. Wartungshinweis).

- [ ] **Step 2: Tests schreiben** (`tests/test_source_inberlinwohnen.py`). Helfer, die spätere Tasks mitbenutzen:

```python
import html, json
from pathlib import Path
from collector.sources import inberlinwohnen as ibw

FIX = Path(__file__).parent / "fixtures"
REAL = (FIX / "inberlinwohnen_page1.html").read_text(encoding="utf-8")
SEARCH = {"name": "L"}
KEYS = {"id", "source", "title", "price", "location", "description", "url", "image", "search_name"}

def wrap(v):
    """Livewire-Verpackung: Listen/Objekte als [wert, {"s": "arr"}]."""
    if isinstance(v, dict):
        return [{k: wrap(x) for k, x in v.items()}, {"s": "arr"}]
    if isinstance(v, list):
        return [[wrap(x) for x in v], {"s": "arr"}]
    return v

def snap(data):
    payload = {"data": {k: wrap(v) for k, v in data.items()}, "memo": {"id": "x"}}
    return f'<div wire:snapshot="{html.escape(json.dumps(payload, ensure_ascii=False))}"></div>'

def item(id=1, **over):
    base = {"id": id, "objectId": f"O/{id}", "title": f"Wohnung {id}",
            "deeplink": f"https://www.degewo.de/de/properties/W{id}.html",
            "rooms": "3,0", "area": "84,39", "rentNet": "1.221,97", "extraCosts": "243,20",
            "rentGross": 1465.17, "occupationDate": "01.02.2027",
            "imagePath": f"images/apartments/{id}.webp",
            "address": {"street": "Knyphausenweg", "number": "8", "zipCode": "12349", "district": "Pankow"},
            "company": {"name": "degewo "},
            "details": [[{"label": "WBS", "value": "nicht erforderlich"}]]}
    base.update(over)
    return base

def page(item_ids, items, per_page=10):
    return ("<html><body>" + snap({"itemIds": item_ids, "itemsPerPage": per_page})
            + "".join(snap({"item": i}) for i in items) + "</body></html>")
```

Tests (Name → Kern der Prüfung):

```python
def test_constants():
    assert ibw.NAME == "inberlinwohnen" and ibw.INVENTORY_MODE == "complete"
    assert not hasattr(ibw, "check_alive")

def test_real_page_is_read_completely():
    p = ibw.parse_page(REAL, SEARCH)
    assert p.raw_count == 10 and p.readable == 10 and len(p.listings) == 10
    assert p.per_page == 10 and len(p.item_ids) > 100 and ibw.page_ok(p, 1)
    for l in p.listings:
        assert set(l) == KEYS and l["source"] == "inberlinwohnen" and l["search_name"] == "L"
        assert l["id"].startswith("inberlinwohnen-") and l["url"].startswith("https://")
        assert l["title"] and l["location"] and l["price"]
    assert {int(l["id"].split("-")[1]) for l in p.listings} <= set(p.item_ids)

def test_parse_returns_the_common_triple():
    listings, raw, ok = ibw.parse(REAL, SEARCH)
    assert ok and raw == 10 and len(listings) == 10

def test_field_mapping():
    (l,) = ibw.parse_page(page([7], [item(7)]), SEARCH).listings
    assert l["id"] == "inberlinwohnen-7" and l["title"] == "Wohnung 7"
    assert l["price"] == "1.465,17 € warm"
    assert l["location"] == "Pankow – Knyphausenweg 8, 12349"
    assert l["url"] == "https://www.degewo.de/de/properties/W7.html"
    assert l["image"] == "https://www.inberlinwohnen.de/img/images/apartments/7.webp"
    for part in ("degewo", "3,0", "84,39", "1.221,97", "243,20", "nicht erforderlich", "01.02.2027"):
        assert part in l["description"]

def test_price_falls_back_to_cold_rent_and_missing_image_is_empty():
    (l,) = ibw.parse_page(page([1], [item(1, rentGross=None, imagePath=None)]), SEARCH).listings
    assert l["price"] == "1.221,97 € kalt" and l["image"] == ""

def test_item_as_one_element_list_is_read():                     # Review Focus 2
    text = "<html>" + snap({"itemIds": [1], "itemsPerPage": 10}) + snap({"item": [item(1)]}) + "</html>"
    assert len(ibw.parse_page(text, SEARCH).listings) == 1

def test_entities_and_encoded_links_survive():                   # Review Focus 3
    it = item(1, title='Hell & "ruhig" – Schöneberg',
              deeplink="https://stadtundland.de/wohnungssuche/1001%2F6562%2F00083?a=1&b=2")
    (l,) = ibw.parse_page(page([1], [it]), SEARCH).listings
    assert l["title"] == 'Hell & "ruhig" – Schöneberg'
    assert l["url"] == "https://stadtundland.de/wohnungssuche/1001%2F6562%2F00083?a=1&b=2"

def ids(search, *items):
    return [l["id"] for l in ibw.parse_page(page([i["id"] for i in items], list(items)), {"name": "L", **search}).listings]

def test_filter_bezirke_ignores_case_and_whitespace():           # Review Focus 4
    a = item(1, address={"district": "Pankow "}); b = item(2, address={"district": "Spandau"})
    assert ids({"bezirke": ["pankow"]}, a, b) == ["inberlinwohnen-1"]
    assert len(ids({"bezirke": []}, a, b)) == 2 and len(ids({}, a, b)) == 2

def test_filter_rooms_range_with_comma_numbers():                # Review Focus 4
    items = [item(1, rooms="2,5"), item(2, rooms="3,0"), item(3, rooms=4), item(4, rooms="5,0")]
    assert ids({"zimmer_von": 3, "zimmer_bis": 4}, *items) == ["inberlinwohnen-2", "inberlinwohnen-3"]
    assert ids({"zimmer_von": 3}, *items) == ["inberlinwohnen-2", "inberlinwohnen-3", "inberlinwohnen-4"]

def test_filter_wbs():
    yes = item(1, details=[[{"label": "WBS", "value": "erforderlich"}]]); no = item(2)
    assert ids({"wbs": "nein"}, yes, no) == ["inberlinwohnen-2"]
    assert ids({"wbs": "ja"}, yes, no) == ["inberlinwohnen-1"]
    assert len(ids({}, yes, no)) == 2

def test_filter_max_total_rent_reads_number_or_german_text():    # Review Focus 4
    items = [item(1, rentGross=1465.17), item(2, rentGross="1.221,97"), item(3, rentGross=900)]
    assert ids({"gesamtmiete_bis": 1300}, *items) == ["inberlinwohnen-2", "inberlinwohnen-3"]

def test_unreadable_filter_field_keeps_the_listing():            # Review Focus 4
    items = [item(1, rooms="unbekannt"), item(2, rooms=None), item(3, rentGross=None),
             item(4, address=None), item(5, details=None)]
    assert ids({"zimmer_von": 3}, items[0], items[1]) == ["inberlinwohnen-1", "inberlinwohnen-2"]
    assert ids({"gesamtmiete_bis": 100}, items[2]) == ["inberlinwohnen-3"]
    assert ids({"bezirke": ["Mitte"]}, items[3]) == ["inberlinwohnen-4"]
    assert ids({"wbs": "nein"}, items[4]) == ["inberlinwohnen-5"]

def test_exclude_keywords_use_the_shared_filter():
    a = item(1, title="Möbliertes Apartment"); b = item(2)
    assert ids({"exclude_keywords": ["möbliert"]}, a, b) == ["inberlinwohnen-2"]
    assert len(ids({}, a, b)) == 2                               # Standard: keine Ausschlüsse

def test_unreadable_flat_is_skipped_but_counted(caplog):
    p = ibw.parse_page(page([1, 2], [item(1), item(2, deeplink=None)]), SEARCH)
    assert p.raw_count == 2 and p.readable == 1 and len(p.listings) == 1
    assert ibw.page_ok(p, 1) and "WARNING" in caplog.text

def test_page_ok_cases():
    assert ibw.page_ok(ibw.parse_page(page([], []), SEARCH), 1)                       # leerer Bestand
    assert not ibw.page_ok(ibw.parse_page((FIX / "inberlinwohnen_no_livewire.html").read_text(), SEARCH), 1)
    assert not ibw.page_ok(ibw.parse_page("", SEARCH), 1)
    assert not ibw.page_ok(ibw.parse_page(page(list(range(1, 26)), [item(i) for i in range(1, 8)]), SEARCH), 1)   # 7 statt 10
    short = ibw.parse_page(page(list(range(1, 26)), [item(i) for i in range(21, 26)]), SEARCH)
    assert ibw.page_ok(short, 3) and not ibw.page_ok(short, 2)                        # letzte Seite: 5 erwartet
    broken = ibw.parse_page(page([1, 2], [item(None), item(2, deeplink="")]), SEARCH)
    assert broken.raw_count == 2 and broken.readable == 0 and not ibw.page_ok(broken, 1)
    assert ibw.page_ok(short, 3, total=25, per_page=10) and not ibw.page_ok(short, 3, total=40, per_page=10)

def test_parse_page_never_raises_on_garbage_snapshots():
    text = '<div wire:snapshot="kein json"></div><div wire:snapshot="{&quot;data&quot;: 5}"></div>' + page([1], [item(1)])
    assert len(ibw.parse_page(text, SEARCH).listings) == 1
```

- [ ] **Step 3: Laufen lassen** – erwartet: FAIL (Modul fehlt).

- [ ] **Step 4: Modul schreiben (ohne `fetch`).** Festlegungen, die Tests und Signaturen nicht bestimmen:
  - Snapshots per Regex `wire:snapshot="([^"]*)"` aus dem Text holen, `html.unescape`, `json.loads`, dann rekursiv auspacken: Ein Paar `[wert, {"s": …}]` (Liste der Länge 2, zweites Element ein Objekt mit Schlüssel `"s"`) wird zu `wert`.
  - Wohnungs-Snapshot = `data.item` (Objekt oder einelementige Liste) mit Schlüssel `deeplink`. Lesbar = `id` ist gesetzt und `deeplink` ein nicht leerer Text. Unlesbare mit `log.warning` überspringen, in `raw_count` mitzählen.
  - Listen-Snapshot = `data.itemIds` ist Liste und `data.itemsPerPage` eine Zahl > 0.
  - Zahlen lesen: `int`/`float` direkt; Text deutsch (`"1.221,97"` → 1221.97, `"2,5"` → 2.5); sonst `None`.
  - WBS: in `details` rekursiv das Objekt mit `label == "WBS"` suchen; „nicht erforderlich“ = kein WBS nötig. `wbs`-Filter greift nur bei den Werten `"ja"`/`"nein"`.
  - `price`: Gesamtmiete deutsch formatiert mit zwei Nachkommastellen + `" € warm"`; ohne `rentGross` der Text aus `rentNet` + `" € kalt"`; ohne beides `""`.
  - `description`: vorhandene Teile mit `" · "` verbunden, in der Reihenfolge Anbieter, `<rooms> Zimmer`, `<area> m²`, `Kaltmiete <rentNet> €`, `Nebenkosten <extraCosts> €`, `WBS <wert>`, `Bezug ab <occupationDate>`; Anbietername mit `strip()`.
  - Schlüsselwort-Filter: `filters.apply_keyword_filter` auf die fertigen Inserate, mit `exclude_keywords` aus der Suche bzw. `[]`, wenn die Suche keins setzt (so macht es `gewobag.py`, dort nachsehen).
  - `page_ok`: Listen-Snapshot vorhanden; erwartete Anzahl `min(per_page, max(0, total − (page_no−1)·per_page))` == `raw_count`; und nicht (`raw_count > 0` und `readable == 0`).

- [ ] **Step 5: Laufen lassen** – `python3 -m pytest tests/test_source_inberlinwohnen.py -q`, erwartet: PASS.

- [ ] **Step 6: Commit** – `git add app/collector/sources/inberlinwohnen.py tests/test_source_inberlinwohnen.py tests/fixtures/inberlinwohnen_*.html && git commit -m "Parse inberlinwohnen result pages"`

---

### Task 5: Abruf – Seiten, voller Lauf, Rückzug, `present_ids`

**Files:**
- Modify: `app/collector/sources/inberlinwohnen.py`
- Test: `tests/test_source_inberlinwohnen_fetch.py`

**Interfaces:**
- Consumes: `parse_page`, `page_ok`, `Page`, `PREFIX` (Task 4); `FetchResult.present_ids` (Task 3); Helfer `item`, `page` aus `tests/test_source_inberlinwohnen.py` (per `from test_source_inberlinwohnen import item, page` – `tests/` liegt durch `conftest.py` im Importpfad; falls nicht, die zwei Helfer nach `conftest.py` verschieben).
- Produces: `fetch(search: dict) -> FetchResult`; `reset_state() -> None`; Modul-Attribute `_now` (Standard `datetime.now`) und `_sleep` (Standard `time.sleep`) als Stellen für Tests; Konstanten `PAGES_PER_CYCLE = 2`, `MAX_PAGES = 150`, `FULL_RETRY_SECONDS = 3600`, `HEADERS`.
- Abruf-Form (Tests hängen daran): `requests.get(URL, params={"page": n}, headers=HEADERS, timeout=(10, 30))`.

- [ ] **Step 1: Tests schreiben** (`tests/test_source_inberlinwohnen_fetch.py`)

```python
from datetime import datetime, timedelta
import pytest
from conftest import FakeResponse
from collector.sources import inberlinwohnen as ibw
from test_source_inberlinwohnen import item, page

T0 = datetime(2026, 12, 14, 12, 0)
S = {"name": "L", "zimmer_von": 3}

class Portal:
    """Gestelltes Portal: Bestand = Liste von Wohnungen, neueste zuerst."""
    def __init__(self, items, per_page=10):
        self.items, self.per_page, self.calls, self.fail = items, per_page, [], {}
    def get(self, url, params=None, **kw):
        n = params["page"]; self.calls.append(n)
        assert kw["timeout"] == (10, 30) and url == ibw.URL
        if n in self.fail:
            return self.fail[n]
        chunk = self.items[(n - 1) * self.per_page: n * self.per_page]
        return FakeResponse(text=page(sorted(i["id"] for i in self.items), chunk, self.per_page))

@pytest.fixture
def env(monkeypatch):
    ibw.reset_state()
    clock = {"now": T0, "slept": []}
    monkeypatch.setattr(ibw, "_now", lambda: clock["now"])
    monkeypatch.setattr(ibw, "_sleep", clock["slept"].append)
    def portal(items, **kw):
        p = Portal(items, **kw); monkeypatch.setattr(ibw.requests, "get", p.get); return p
    clock["portal"] = portal
    return clock

def stock(n, **over):          # n Wohnungen, IDs n..1 (neueste zuerst), alle 3 Zimmer
    return [item(i, **over) for i in range(n, 0, -1)]
def P(*ns): return {f"inberlinwohnen-{n}" for n in ns}
```

Tests:

```python
def test_first_fetch_is_a_full_run_then_two_pages(env):
    p = env["portal"](stock(35))
    r = ibw.fetch(S)
    assert p.calls == [1, 2, 3, 4] and r.outcome == "ok" and r.raw_count == 35 and len(r.listings) == 35
    assert all(1 <= s <= 2 for s in env["slept"]) and len(env["slept"]) == 3
    p.calls.clear()
    r = ibw.fetch(S)
    assert p.calls == [1, 2] and r.outcome == "ok" and r.raw_count == 20

def test_full_run_again_on_next_day_and_on_changed_search(env):
    p = env["portal"](stock(35)); ibw.fetch(S); p.calls.clear()
    ibw.fetch({**S, "zimmer_von": 2}); assert p.calls == [1, 2, 3, 4]      # Suche geändert
    p.calls.clear(); env["now"] = T0 + timedelta(days=1)
    ibw.fetch(S); assert p.calls == [1, 2, 3, 4]                            # neuer Tag

def test_stock_smaller_than_two_pages(env):
    p = env["portal"](stock(7)); r = ibw.fetch(S)
    assert p.calls == [1] and r.outcome == "ok" and r.raw_count == 7
    p.calls.clear(); ibw.fetch(S); assert p.calls == [1]

def test_empty_stock_is_ok(env):
    env["portal"]([]); r = ibw.fetch(S)
    assert r.outcome == "ok" and r.listings == [] and r.present_ids == set()

def test_present_ids_before_and_after_a_full_run(env):
    items = stock(30); items[25] = item(5, rooms="1,0")                    # ID 5 passt nicht zum Filter
    p = env["portal"](items); p.fail[3] = FakeResponse(status=503)
    assert ibw.fetch(S).outcome == "error"                                 # voller Lauf scheitert
    r = ibw.fetch(S)                                                       # normaler Lauf, noch kein M
    assert p.calls[-2:] == [1, 2] and r.present_ids == P(*range(1, 31))    # im Zweifel alle
    p.fail.clear(); env["now"] = T0 + timedelta(seconds=ibw.FULL_RETRY_SECONDS)
    r = ibw.fetch(S)                                                       # voller Lauf gelingt
    assert r.present_ids == P(*range(1, 31)) - P(5)
    p.items = [i for i in p.items if i["id"] != 12]                        # 12 verschwindet (Seite 2 von 3)
    r = ibw.fetch(S)
    assert "inberlinwohnen-12" not in r.present_ids and "inberlinwohnen-3" in r.present_ids

def test_new_matching_flat_enters_present_ids_on_a_normal_run(env):
    p = env["portal"](stock(30)); ibw.fetch(S)
    p.items.insert(0, item(31)); r = ibw.fetch(S)
    assert p.calls[-2:] == [1, 2] and "inberlinwohnen-31" in r.present_ids
    r = ibw.fetch(S); assert "inberlinwohnen-31" in r.present_ids          # bleibt gemerkt

def test_narrowed_filter_drops_old_matches(env):
    env["portal"](stock(30))
    assert len(ibw.fetch(S).present_ids) == 30
    assert ibw.fetch({**S, "bezirke": ["Mitte"]}).present_ids == set()      # alle Wohnungen liegen in Pankow

def test_failed_full_run_backs_off_for_an_hour(env):
    p = env["portal"](stock(35)); p.fail[4] = FakeResponse(status=500)
    r = ibw.fetch(S)
    assert r.outcome == "error" and r.http_status == 500 and r.listings == [] and r.present_ids is None
    p.calls.clear(); env["now"] = T0 + timedelta(minutes=5)
    assert ibw.fetch(S).outcome == "ok" and p.calls == [1, 2]              # normaler Lauf dazwischen
    p.calls.clear(); env["now"] = T0 + timedelta(seconds=ibw.FULL_RETRY_SECONDS - 1)
    ibw.fetch(S); assert p.calls == [1, 2]
    p.calls.clear(); p.fail.clear(); env["now"] = T0 + timedelta(seconds=ibw.FULL_RETRY_SECONDS)
    ibw.fetch(S); assert p.calls == [1, 2, 3, 4]
    p.calls.clear(); ibw.fetch(S); assert p.calls == [1, 2]                # erledigt für heute

def test_page_without_livewire_data_is_suspect_and_gives_no_partial_result(env):
    p = env["portal"](stock(35)); p.fail[2] = FakeResponse(text="<html>Wartung</html>")
    r = ibw.fetch(S)
    assert r.outcome == "suspect" and r.http_status == 200 and r.listings == [] and r.present_ids is None

def test_network_error_never_raises(env, monkeypatch):
    def boom(*a, **k): raise OSError("kein Netz")
    monkeypatch.setattr(ibw.requests, "get", boom)
    r = ibw.fetch(S)
    assert r.outcome == "error" and "OSError" in r.error

def test_too_many_pages_is_an_error(env):
    env["portal"](stock((ibw.MAX_PAGES + 1) * 2), per_page=2)
    r = ibw.fetch(S)
    assert r.outcome == "error" and "Seiten" in r.error

def test_flat_shifting_between_pages_is_counted_once(env, monkeypatch):     # Review Focus 5
    p = env["portal"](stock(30))
    orig = p.get
    def shifting(url, params=None, **kw):
        if params["page"] == 2 and not any(i["id"] == 31 for i in p.items):
            p.items.insert(0, item(31))                         # neue Wohnung mitten im Lauf
        return orig(url, params=params, **kw)
    monkeypatch.setattr(ibw.requests, "get", shifting)
    r = ibw.fetch(S)
    got = [l["id"] for l in r.listings]
    assert r.outcome == "ok" and len(got) == len(set(got))
```

- [ ] **Step 2: Laufen lassen** – erwartet: FAIL (`fetch` fehlt).

- [ ] **Step 3: `fetch`, `reset_state` und den Zustand schreiben.**
  - Zustand im Modul: Wörterbuch mit Schlüssel `json.dumps(search, sort_keys=True, ensure_ascii=False)` → `{"full_day": date | None, "matched": set[str] | None, "full_failed_at": datetime | None}`. Wird ein Eintrag für eine Suche mit demselben `name` aber anderem Schlüssel gefunden, den alten löschen (sonst wächst das Wörterbuch bei jeder Config-Änderung).
  - Voller Lauf fällig, wenn `full_day != heute` **und** (`full_failed_at` ist `None` oder liegt mindestens `FULL_RETRY_SECONDS` zurück).
  - Ablauf: Seite 1 holen und prüfen; daraus `total = len(item_ids)`, `per_page`, Seitenzahl `ceil(total / per_page)` (mindestens 1). Voller Lauf: bei Seitenzahl > `MAX_PAGES` Fehler mit Text `"… Seiten, Sicherheitsgrenze {MAX_PAGES} überschritten"`; sonst alle Seiten. Normaler Lauf: `min(PAGES_PER_CYCLE, Seitenzahl)` Seiten. Vor jeder weiteren Seite `_sleep(random.uniform(1, 2))`. Folgeseiten mit `page_ok(p, n, total, per_page)` gegen die Werte von Seite 1 prüfen.
  - Nicht-200 → `FetchResult.failed("HTTP <code> auf Seite <n>", http_status=<code>)`; Seite nicht ok → `FetchResult([], 0, 200, False)`; Ausnahme → `FetchResult.failed(f"{type(e).__name__}: {e}")`. In allen drei Fällen bei einem vollen Lauf `full_failed_at = _now()` setzen, `matched` und `full_day` unverändert lassen.
  - Erfolg: Inserate über alle Seiten nach `id` entdoppeln (erstes gewinnt); `raw_count` = Summe der `raw_count` der Seiten; nach vollem Lauf `full_day = heute`, `full_failed_at = None`, `matched` = IDs der Treffer; nach normalem Lauf mit vorhandenem `matched`: Treffer dazunehmen. `present_ids`: mit `matched` → `matched ∩ {PREFIX + str(i) for i in item_ids von Seite 1}` (`matched` dabei NICHT auf die Schnittmenge kürzen: veraltete Ids schaden nicht, und eine einmalig lückenhafte Id-Liste würde die Treffer sonst bis zum nächsten vollen Lauf verlieren); ohne `matched` → alle `item_ids` mit Präfix.
  - Log wie bei den anderen Quellen: `[inberlinwohnen] [<name>] <kept>/<raw> Inserate nach Filtern (voller Lauf, <n> Seiten)` bzw. ohne Zusatz; Fehler als WARNING.
  - `HEADERS`: an `howoge.py` orientieren, `Accept: text/html,…`, kein `Accept-Encoding`.

- [ ] **Step 4: Laufen lassen** – `python3 -m pytest -q`, erwartet: PASS.

- [ ] **Step 5: Commit** – `git commit -am "Fetch inberlinwohnen with daily full run and present ids"` (neue Testdatei vorher `git add`).

---

### Task 6: Einbindung, Oberfläche, Doku, Probelauf

**Files:**
- Modify: `app/collector/sources/__init__.py`, `app/collector/config.py`, `app/templates/index.html`, `README.md`, `CLAUDE.md`
- Modify: `tests/test_config.py`, `tests/test_dashboard.py`, `tests/test_source_inberlinwohnen.py`

**Interfaces:**
- Consumes: Modul `inberlinwohnen` (Tasks 4–5).
- Produces: `SOURCES["inberlinwohnen"]`, `CONFIG_FILENAMES["inberlinwohnen"] == "inberlinwohnen_config.json"`, `DEFAULT_CONFIGS["inberlinwohnen"]`.

- [ ] **Step 1: Tests anpassen/ergänzen.**
  - `tests/test_source_inberlinwohnen.py`: `test_registry` → `SOURCES["inberlinwohnen"] is ibw`.
  - `tests/test_config.py`: Die nach Quelle parametrisierten Tests (`test_valid_live_configs_pass`, `test_default_configs_are_valid`) um `inberlinwohnen` erweitern; neuer Test `test_inberlinwohnen_default_config`:

```python
def test_inberlinwohnen_default_config():
    cfg = DEFAULT_CONFIGS["inberlinwohnen"]
    assert cfg == {"searches": [{"name": "Landeseigene – ab 3 Zimmer",
                                 "bezirke": ["Friedrichshain-Kreuzberg", "Mitte", "Pankow"],
                                 "zimmer_von": 3, "wbs": "nein"}],
                   "check_interval_seconds": 300}
```

  - `tests/test_dashboard.py`: `test_health_lists_all_three_sources` in `…_all_sources` umbenennen und `inberlinwohnen` mit prüfen; `test_config_roundtrip_per_source` deckt die neue Quelle ab, falls es über `CONFIG_FILENAMES` läuft – sonst ergänzen. Neuer Test `test_index_has_inberlinwohnen_config_box`: `GET /` enthält `config-json-inberlinwohnen` und `saveConfig('inberlinwohnen')`.

- [ ] **Step 2: Laufen lassen** – erwartet: FAIL.

- [ ] **Step 3: Einbinden.**
  - `sources/__init__.py`: Modul importieren und registrieren (Reihenfolge: nach `howoge`).
  - `config.py`: `CONFIG_FILENAMES` und `DEFAULT_CONFIGS` ergänzen (Inhalt wie im Test); Docstring „drei Quellen“ anpassen.
  - `index.html`: überall, wo `howoge` für die Konfiguration vorkommt, das Gleiche für `inberlinwohnen` – CSS-Selektoren (Zeilen ~243/249), mobiler Kasten mit Überschrift `KONFIGURATION – INBERLINWOHNEN` (~507), `SOURCE_LABELS` mit `inberlinwohnen: 'inberlinwohnen'` (~681), `loadConfig('inberlinwohnen')` (~777), Desktop-Ansicht: dritter `fetch('/api/config?source=inberlinwohnen')` und vierter Kasten (~806–828). `loadConfig`/`saveConfig` selbst prüfen: bilden sie die Element-ID aus dem Quellennamen, ist nichts weiter nötig; haben sie eine feste Zuordnung, dort ergänzen.

- [ ] **Step 4: Alle Tests** – `python3 -m pytest -q`, erwartet: PASS.

- [ ] **Step 5: Probelauf gegen das echte Portal** (lokal, eigener Datenordner, ein Zyklus):

```bash
mkdir -p /tmp/ibw-probe && DATA_DIR=/tmp/ibw-probe PYTHONPATH=app python3 -c "
import logging; logging.basicConfig(level=logging.INFO)
from collector.sources import inberlinwohnen as m
from collector.config import DEFAULT_CONFIGS
s = DEFAULT_CONFIGS['inberlinwohnen']['searches'][0]
r = m.fetch(s); print(r.outcome, r.raw_count, len(r.listings), len(r.present_ids or []))
for l in r.listings[:5]: print(l['id'], l['price'], l['location'], l['url'], l['image'])
r = m.fetch(s); print('zweiter Lauf', r.outcome, r.raw_count)"
```

Erwartet: erster Lauf `ok` mit `raw_count` in der Größe des Bestands (einige Hundert) und etwa 55 Seiten im Log, zweiter Lauf `ok` mit `raw_count == 20`. Im Ergebnis notieren, wie viele Wohnungen übersprungen wurden (WARNING-Zeilen) und ob WBM/berlinovo vorkommen.

- [ ] **Step 6: Bild-Adresse prüfen.** Eine `image`-Adresse aus Step 5 mit `curl -sI` abrufen. Bei HTTP 200 mit `content-type: image/…` bleibt sie. Sonst im Seiten-HTML nach dem Dateinamen suchen und das richtige Muster übernehmen; findet sich keins, liefert das Modul `image = ""` (Test `test_field_mapping` entsprechend anpassen). Ergebnis im Commit-Text nennen.

- [ ] **Step 7: Doku.**
  - `README.md`: Quelle in der Übersicht, Abschnitt mit Beispiel-Config und Feldtabelle (`bezirke`, `zimmer_von`, `zimmer_bis`, `wbs`, `gesamtmiete_bis`, `exclude_keywords`), Hinweise „nur ganze Bezirke“, „erwartet wird eine Suche; mehrere laden die Seiten je Suche erneut“, „voller Lauf einmal täglich, nach Neustart und nach Änderung der Suche“; Dateiliste um `inberlinwohnen_config.json` und das Modul ergänzen; `/api/health`-Abschnitt nennt vier Quellen.
  - `CLAUDE.md`: Architektur-Abschnitt um die Quelle ergänzen (Livewire-Snapshots, `present_ids`, voller Lauf/Rückzug im Arbeitsspeicher) und einen Abschnitt „Zusammenfassen über `match_key`“ (Regel nur für `gewobag.de`/`howoge.de` und warum – GESOBAU-Links ohne Pfadsegment; Sichtbarkeits-, `is_new`- und `hide`-Regel; „jede spätere Auswertung wie Push muss über `match_key` gehen“).

- [ ] **Step 8: Abschlussprüfung** – `python3 -m pytest -q` und `python3 -m py_compile app/collector/*.py app/collector/sources/*.py app/dashboard.py`, beide ohne Fehler.

- [ ] **Step 9: Commit** – `git add -A app tests README.md CLAUDE.md && git commit -m "Register inberlinwohnen source and document it"`

---

## Nach dem Plan (nicht Teil der Tasks)

Ausrollen erst auf Zuruf des Nutzers: Zweig nach `main` bringen, `git push origin main`, dann auf dem Server `cd /opt/wohnungsmonitor-docker && git pull && docker compose up -d --build`. Beim ersten Start rüstet der Store die Spalte nach; der erste Zyklus außerhalb der Nachtruhe ist ein voller Lauf (~2 Minuten). Nach einigen Tagen lässt sich an den doppelt gemeldeten Gewobag-/HOWOGE-Wohnungen (`first_seen_at` beider Zeilen je `match_key`) ablesen, wie viel später das Portal meldet.
