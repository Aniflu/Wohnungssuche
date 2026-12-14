# Private Großvermieter (Vonovia, Deutsche Wohnen, Adler) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Drei neue Quellen `vonovia`, `deutschewohnen`, `adler` im Sammler, gefiltert auf Postleitzahlen und Zimmer, mit Bestandsabgleich wie Gewobag.

**Architecture:** Vonovia und Deutsche Wohnen teilen sich `sources/vonovia_api.py` (Zugangsschlüssel + Blättern + Umwandeln); die Quellen-Module sind dünn. Adler parst eine HTML-Ergebnisseite. Gefiltert wird lokal über einen gemeinsamen Helfer in `filters.py`; der ganze Berliner Bestand geht als `present_ids` in den Abgleich. Dashboard-Konfigurationsseite wird per Jinja aus einer Quellenliste erzeugt.

**Tech Stack:** Python 3.12, requests, beautifulsoup4, Flask/Jinja, pytest.

**Spec:** `docs/superpowers/specs/2026-12-14-private-vermieter-design.md`

## Global Constraints

- Keine neuen Laufzeit-Abhängigkeiten (requests, beautifulsoup4 sind schon da).
- Tests ohne Netz; HTTP wird per monkeypatch ersetzt (`tests/conftest.py`).
- `fetch(search)` wirft nie; jeder Fehler wird `FetchResult.failed(...)`.
- Kein eigenes `Accept-Encoding` senden (siehe CLAUDE.md).
- `requests.Session` nur innerhalb eines einzelnen `fetch`-Aufrufs, nie über Abrufe hinweg.
- IDs: `vonovia-<wrk_id>`, `deutschewohnen-<wrk_id>`, `adler-<data-object-id>`.
- `INVENTORY_MODE = "complete"` für alle drei; `present_ids` = alle lesbaren Berliner Mietwohnungen vor den eigenen Filtern.
- Intervalle: Vonovia und Deutsche Wohnen `check_interval_seconds: 1050`, Adler `600`.
- Log-Zeilen und Kommentare auf Deutsch, Log-Präfix `[<NAME>] [<Suchname>] …`.
- Tests: `python3 -m pytest -q` vom Repo-Wurzelverzeichnis.

## Review Focus

1. Zugangsschlüssel-Abruf liefert 200, aber kein JSON oder kein `token` → `failed`, Fehlertext nennt „Zugangsschlüssel“; es wird keine Liste abgefragt.
2. Liste antwortet 406/403/429 → `failed` mit HTTP-Status; Ausgang „error“, nichts wird als verschwunden gezählt.
3. Einträge/Karten vorhanden, aber keiner lesbar (Formatwechsel) → `page_ok = False` + WARNING (stiller Ausfall).
4. `MAX_PAGES` erreicht, obwohl `count` noch mehr verspricht → nicht `ok`.
5. Adler-Seite ohne Trefferzähler und ohne Karten (Fehlerseite/Umbau) → nicht `ok`; Zähler „0“ und keine Karten → `ok` mit leerer Liste.

---

### Task 1: Gebietsfilter + Vonovia-Unterbau + Quellen `vonovia` und `deutschewohnen`

**Files:**
- Modify: `app/collector/filters.py` (neue Funktion)
- Create: `app/collector/sources/vonovia_api.py`, `app/collector/sources/vonovia.py`, `app/collector/sources/deutschewohnen.py`
- Modify: `tests/conftest.py` (Helfer `FakeSession`)
- Test: `tests/test_filters_area.py`, `tests/test_source_vonovia.py`
- Fixtures (schon eingecheckt): `tests/fixtures/vonovia_list.json` (19 Einträge, `count` 19), `tests/fixtures/deutschewohnen_list.json` (erste Seite, 50 Einträge, `count` 81)

**Interfaces:**
- Produces: `filters.area_match(plz: str | int | None, rooms: float | None, search: dict) -> bool` — `search["plz"]` fehlt/leer → jede PLZ passt; Vergleich als Text (`str(p).strip()`), Zahlen in der Konfiguration erlaubt; `min_rooms`/`max_rooms` fehlend = keine Grenze; `rooms is None` → passt (lieber eins zu viel).
- Produces: `vonovia_api.Brand` (dataclass: `name, origin, list_path, data_set, extra_params, detail_base`), `vonovia_api.parse_entries(entries: list, brand: Brand, search: dict) -> tuple[list[dict], set[str], int, int]` = (Inserate nach Filtern, present_ids, raw_count, unlesbare), `vonovia_api.fetch_brand(brand: Brand, search: dict) -> FetchResult`.
- Produces: Module `vonovia` / `deutschewohnen` mit `NAME`, `INVENTORY_MODE = "complete"`, `BRAND`, `parse(text, search) -> (listings, raw_count, page_ok)` (eine Listenseite als JSON-Text), `fetch(search) -> FetchResult`.
- Produces (conftest): `FakeSession(responses: list[FakeResponse])` mit `.get(url, **kw)` (gibt die Antworten der Reihe nach zurück, merkt `calls: list[tuple[url, kw]]`), `.close()`, Kontextmanager.

Feste Werte (aus der Spec):
- `TOKEN_PATH = "/api/real-estate/search-token"` → `GET {origin}{TOKEN_PATH}?dataSet={data_set}`, Antwort `{"token": "..."}`.
- `COMMON_PARAMS = "rentType=miete&city=Berlin&immoType=wohnung&priceMax=9999&sizeMin=0&minRooms=1&floor=Beliebig&subsidizedHousingPermit=egal&disabilityAccess=egal&balcony=egal&furnished=0&seniorFriendly=0"`
- Liste: `GET {origin}{list_path}?{COMMON_PARAMS}{extra_params}&limit=50&offset={offset}` mit Kopfzeilen `HEADERS` + `x-von-search-token: <token>`; `PAGE_LIMIT = 50`, `MAX_PAGES = 10`.
- `HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36", "Accept": "application/json", "Accept-Language": "de-DE,de;q=0.9"}`
- Vonovia: `origin="https://www.vonovia.de"`, `list_path="/api/real-estate/list"`, `data_set="vonovia"`, `extra_params="&locationDisplay=Berlin&lift=0&parking=0&cellar=0&garden=0"`, `detail_base="https://www.vonovia.de/zuhause-finden/immobilien"`.
- Deutsche Wohnen: `origin="https://www.deutsche-wohnen.com"`, `list_path="/api/deuwo-real-estate/list"`, `data_set="deuwo"`, `extra_params="&dataSet=deuwo"`, `detail_base="https://www.deutsche-wohnen.com/mieten/mietangebote"`.
- Blättern: weiter, solange `offset < paging.info.count` und die letzte Seite `PAGE_LIMIT` Einträge hatte. Ist nach `MAX_PAGES` Seiten `offset < count`, Ergebnis nicht ok (`FetchResult.failed("Mehr als 10 Seiten …", 200)`).
- Inserat: `id` = `f"{name}-{wrk_id}"`, `source` = name, `title` = `titel.strip()`, `price` = Kaltmiete gerundet mit Tausenderpunkt + `" € kalt"` (1769.89 → `"1.770 € kalt"`), `location` = `f"{strasse}, {plz} {ort}"`, `description` = `"3 Zimmer, 71,83 m²"` (Zimmer ganzzahlig wenn ganz, sonst mit Komma; Fläche zwei Nachkommastellen mit Komma), `url` = `f"{detail_base}/{slug}"`, `image` = `preview_img_url` oder `""`, `search_name` = Suchname. Danach `filters.apply_keyword_filter` (Standard `exclude_keywords` = `[]`, wie Gewobag — `search.setdefault` nicht verändern, sondern `exclude_keywords` aus der Suche oder `[]` übergeben).
- Eintrag unlesbar (kein `wrk_id` oder kein `slug`) → zählt als unlesbar, nicht in present/raw. Einträge mit `vermarktungsart_miete != "1"` → stillschweigend übersprungen (weder raw noch unlesbar).
- `page_ok`: Antwort ist JSON-Objekt mit Liste `results`; außerdem `False`, wenn es Einträge gab, aber keiner lesbar war. Unlesbare > 0 → eine WARNING mit Anzahl.
- Fehlertexte: Schlüssel-Schritt `"Zugangsschlüssel: HTTP 500"` / `"Zugangsschlüssel: kein token"`; Listen-Schritt `"Liste Seite 2: HTTP 406"`; Netzwerkfehler `"<Schritt>: <ExceptionName>: <msg>"`. `http_status` jeweils mitgeben, wenn bekannt.

- [ ] **Step 1: Tests für `area_match` schreiben** (`tests/test_filters_area.py`)

```python
from collector.filters import area_match

def test_empty_or_missing_plz_list_matches_everything():
    assert area_match("12345", 2, {"name": "t"})
    assert area_match("12345", 2, {"name": "t", "plz": []})

def test_plz_list_as_text_or_number():
    assert area_match("10437", 3, {"plz": ["10437"]})
    assert area_match("10437", 3, {"plz": [10437]})
    assert area_match(10437, 3, {"plz": ["10437"]})
    assert not area_match("10965", 3, {"plz": ["10437"]})

def test_room_bounds_and_unknown_rooms():
    s = {"min_rooms": 3, "max_rooms": 4}
    assert area_match("1", 3, s) and area_match("1", 4, s)
    assert not area_match("1", 2.5, s) and not area_match("1", 5, s)
    assert area_match("1", None, s)
```

- [ ] **Step 2: Laufen lassen** – `python3 -m pytest -q tests/test_filters_area.py` → FAIL (ImportError).
- [ ] **Step 3: `area_match` in `app/collector/filters.py` umsetzen.** Laufen lassen → PASS.

- [ ] **Step 4: `FakeSession` in `tests/conftest.py` ergänzen und Quellentests schreiben** (`tests/test_source_vonovia.py`). Testfälle (Namen und Kernaussagen; die Sitzung per `monkeypatch.setattr(vonovia_api.requests, "Session", lambda: fake)` ersetzen):

```python
# Testdaten: json.load(open(FIXTURES / "vonovia_list.json")) usw.
def test_vonovia_fetch_gets_token_then_list(monkeypatch):
    # Antworten: Token {"token": "abc"}, dann vonovia_list.json
    # search = {"name": "V", "plz": ["10965"], "min_rooms": 3}
    r = vonovia.fetch(search)
    assert r.outcome == "ok" and r.raw_count == 19
    assert [l["id"] for l in r.listings] == ["vonovia-1439900031"]
    assert len(r.present_ids) == 19 and "vonovia-1439900031" in r.present_ids
    l = r.listings[0]
    assert l["price"] == "1.770 € kalt"
    assert l["location"] == "Eylauer Str. 15 a, 10965 Berlin OT Kreuzberg"
    assert l["description"] == "3 Zimmer, 71,83 m²"
    assert l["url"] == "https://www.vonovia.de/zuhause-finden/immobilien/charmante-3-zimmer-wohnung-mit-idealem-wohnkomfort-82-1439900031"
    token_url, _ = fake.calls[0]
    assert token_url == "https://www.vonovia.de/api/real-estate/search-token?dataSet=vonovia"
    list_url, kw = fake.calls[1]
    assert "locationDisplay=Berlin" in list_url and list_url.endswith("&limit=50&offset=0")
    assert kw["headers"]["x-von-search-token"] == "abc"
    assert "Accept-Encoding" not in kw["headers"]

def test_deutschewohnen_pages_until_count(monkeypatch):
    # Seite 1 = deutschewohnen_list.json (50 Einträge, count 81);
    # Seite 2 = 31 Einträge (Kopien aus Seite 1 mit neuen wrk_id/slug), count 81
    # search = {"name": "D", "plz": ["10243", "10365"], "min_rooms": 3}
    assert r.raw_count == 81 and len(r.present_ids) == 81
    assert {"deutschewohnen-1649520009", "deutschewohnen-1649550001",
            "deutschewohnen-1643670003"} <= {l["id"] for l in r.listings}
    assert fake.calls[2][0].endswith("&offset=50")   # calls[0] = Token
    assert "dataSet=deuwo" in fake.calls[1][0]

def test_token_without_token_field_fails_without_list_call(monkeypatch):
    # Token-Antwort 200, json {} -> r.outcome == "error", "Zugangsschlüssel" in r.error, len(fake.calls) == 1

def test_token_not_json_fails(monkeypatch):           # 200 mit HTML-Text -> error, "Zugangsschlüssel"
def test_list_406_fails_with_status(monkeypatch):     # r.outcome == "error", r.http_status == 406, "Liste Seite 1" in r.error
def test_network_error_never_raises(monkeypatch):     # Session.get wirft requests.ConnectionError -> error
def test_more_than_max_pages_is_not_ok(monkeypatch):  # jede Listenseite 50 Einträge, count 10_000 -> r.outcome != "ok", 1 + 10 Aufrufe
def test_non_rental_entries_are_skipped():           # parse_entries mit vermarktungsart_miete "0" -> raw_count zählt sie nicht
def test_all_entries_unreadable_is_not_page_ok(caplog):
    # vonovia.parse(json.dumps({"results": [{"titel": "x"}, {"titel": "y"}]}), {"name": "t"})
    # -> page_ok False, WARNING im Log
def test_empty_results_is_ok():                        # parse('{"results": [], "paging": {"info": {"count": 0}}}') -> ([], 0, True)
def test_results_missing_is_not_ok():                  # parse('{"error": "x"}') -> page_ok False
def test_exclude_keywords_apply():                     # Suche mit exclude_keywords ["nachmieter"] entfernt 1643670003 ("kurzfristiger Nachmieter gesucht!")
```

- [ ] **Step 5: Laufen lassen** – `python3 -m pytest -q tests/test_source_vonovia.py` → FAIL (ModuleNotFoundError).
- [ ] **Step 6: `vonovia_api.py`, `vonovia.py`, `deutschewohnen.py` umsetzen** mit den festen Werten oben. Die Quellen-Module registrieren sich noch NICHT in `sources/__init__.py` (Task 3).
- [ ] **Step 7: Laufen lassen** – Einzeltests PASS, dann `python3 -m pytest -q` → alles grün.
- [ ] **Step 8: Commit** – `Add Vonovia and Deutsche Wohnen sources with area filter`.

### Task 2: Quelle `adler`

**Files:**
- Create: `app/collector/sources/adler.py`
- Test: `tests/test_source_adler.py`
- Fixture (schon eingecheckt): `tests/fixtures/adler_results.html` (13 Karten, Zähler 13)

**Interfaces:**
- Consumes: `filters.area_match`, `filters.apply_keyword_filter`, `FetchResult` (mit `present_ids`).
- Produces: Modul `adler` mit `NAME = "adler"`, `INVENTORY_MODE = "complete"`, `SEARCH_URL`, `parse_page(text: str, search: dict) -> tuple[list[dict], set[str], int, bool]` = (Inserate nach Filtern, present_ids, raw_count, page_ok), `parse(text, search) -> (listings, raw_count, page_ok)`, `fetch(search) -> FetchResult`.

Feste Werte:
- `SEARCH_URL = "https://www.adler-group.com/suche/wohnung?tx_adleropenimmo_filterbig%5Bsearch%5D%5Bcity%5D=Berlin"`, ein `requests.get` mit Browser-`User-Agent` und `Accept-Language: de-DE,de;q=0.9`, timeout 20.
- Karte: `div.single-object[data-object-id]`. Titel: Text von `h3` (Leerraum zusammengezogen). Link: `href` von `.object-headline a`, relativ → `https://www.adler-group.com` davor. Bild: URL aus `style="background-image: url('…')"` von `.single-object-preview-image`, sonst `""`. Tabellenzellen (`table td`, Text mit zusammengezogenem Leerraum): Straße = erste Zelle; Fläche = Zelle mit Muster `([\d.,]+)\s*qm`; PLZ = Zelle mit `^(\d{5})\s`; Zimmer = Zelle `^(\d+(?:,\d+)?)(\s*Zimmer)?$` (die 1-Zimmer-Karten haben nur „1“); Preis = Zelle mit `€`.
- Inserat: `id` `adler-<id>`, `price` `"2.283 €"` (Zahl aus der Zelle + `" €"`), `location` `"Röbellweg 4/6, 13125 Berlin"`, `description` `"4 Zimmer, 129,54 m²"`, `search_name`.
- Karte ohne `data-object-id`, Link oder PLZ → unlesbar (WARNING mit Anzahl), nicht in present/raw.
- `page_ok`: `span.object-found-count` vorhanden; `False`, wenn Karten da waren, aber keine lesbar.

- [ ] **Step 1: Tests schreiben** (`tests/test_source_adler.py`):

```python
HTML = (FIXTURES / "adler_results.html").read_text(encoding="utf-8")

def test_parses_all_cards_and_filters_by_area():
    listings, present, raw, ok = adler.parse_page(HTML, {"name": "A", "plz": ["13125"], "min_rooms": 3})
    assert ok and raw == 13 and len(present) == 13
    assert [l["id"] for l in listings] == ["adler-639", "adler-775", "adler-823"]
    l = listings[0]
    assert l["price"] == "2.283 €"
    assert l["location"] == "Röbellweg 4/6, 13125 Berlin"
    assert l["description"] == "4 Zimmer, 129,54 m²"
    assert l["url"].startswith("https://www.adler-group.com/expose?")
    assert "&amp;" not in l["url"]
    assert l["image"].startswith("https://resources.everreal.co/")

def test_one_room_cards_without_word_zimmer():
    listings, *_ = adler.parse_page(HTML, {"name": "A", "max_rooms": 1})
    assert {l["id"] for l in listings} == {"adler-1033", "adler-1039"}

def test_page_without_counter_and_cards_is_not_ok():
    assert adler.parse_page("<html><body>Wartung</body></html>", {"name": "A"})[3] is False

def test_counter_zero_without_cards_is_ok():
    html = '<h1><span class="object-found-count">0</span> Ergebnisse</h1>'
    assert adler.parse_page(html, {"name": "A"}) == ([], set(), 0, True)

def test_cards_present_but_unreadable_is_not_ok(caplog):
    html = ('<span class="object-found-count">2</span>'
            '<div class="single-object" data-object-id="1"><h3>x</h3></div>'
            '<div class="single-object" data-object-id="2"><h3>y</h3></div>')
    assert adler.parse_page(html, {"name": "A"})[3] is False
    # WARNING im caplog

def test_fetch_ok_sets_present_ids(monkeypatch):     # capture_get mit HTML -> outcome ok, present_ids 13, URL == SEARCH_URL, kein Accept-Encoding
def test_fetch_http_500_fails(monkeypatch):           # outcome error, http_status 500
def test_fetch_network_error_never_raises(monkeypatch)
```

- [ ] **Step 2: Laufen lassen** → FAIL.
- [ ] **Step 3: `adler.py` umsetzen** (BeautifulSoup). Noch nicht registrieren.
- [ ] **Step 4: Laufen lassen** → PASS, dann ganze Suite grün.
- [ ] **Step 5: Commit** – `Add Adler source`.

### Task 3: Einbindung, Dashboard, Doku

**Files:**
- Modify: `app/collector/sources/__init__.py`, `app/collector/config.py`, `app/dashboard.py` (Route `/`), `app/templates/index.html`, `CLAUDE.md`, `README.md`
- Test: `tests/test_dashboard.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: Module `vonovia`, `deutschewohnen`, `adler` (Tasks 1–2).
- Produces: `config.DEFAULT_TARGET_PLZ: list[str]`, `config.SOURCE_LABELS: dict[str, str]` (Reihenfolge = Anzeige-Reihenfolge), Einträge in `CONFIG_FILENAMES` / `DEFAULT_CONFIGS` / `SOURCES`.

Feste Werte:
- `DEFAULT_TARGET_PLZ = ["10405", "10407", "10409", "10435", "10437", "10439", "10115", "10117", "10119", "10178", "10179", "13347", "13349", "13351", "13353", "13355", "13357", "13359", "13086", "13088", "13089", "13156", "13158", "13187", "13189", "10243", "10245", "10247", "10249", "10365", "10367", "10369"]`
- `CONFIG_FILENAMES`: `"vonovia": "vonovia_config.json"`, `"deutschewohnen": "deutschewohnen_config.json"`, `"adler": "adler_config.json"`.
- `DEFAULT_CONFIGS`: je `{"searches": [{"name": "<Label> – Prenzlauer Berg und Umgebung", "plz": list(DEFAULT_TARGET_PLZ), "min_rooms": 3}], "check_interval_seconds": 1050}` für vonovia/deutschewohnen, `600` für adler.
- `SOURCE_LABELS = {"kleinanzeigen": "Kleinanzeigen", "gewobag": "Gewobag", "howoge": "HOWOGE", "inberlinwohnen": "inberlinwohnen", "vonovia": "Vonovia", "deutschewohnen": "Deutsche Wohnen", "adler": "Adler"}`.
- Dashboard: `render_template("index.html", source_labels=SOURCE_LABELS)`. Im Template: mobile Konfigurationsseite per `{% for key, label in source_labels.items() %}` (Textarea-ID über die bestehende Regel `configElId`: `config-json` für kleinanzeigen, sonst `config-json-<key>`; Knopf `saveConfig('<key>')`; Überschrift `KONFIGURATION – <LABEL in Großbuchstaben>`); JS `const SOURCE_LABELS = {{ source_labels|tojson }};` ersetzt das feste Objekt; `showScreen('config')` und die Desktop-Konfigurationsansicht laden/erzeugen die Felder über `Object.keys(SOURCE_LABELS)` statt fester Aufrufe. Der Hinweis „Nach dem Speichern Crawler neu starten“ wird zu „Änderungen werden beim nächsten Durchlauf übernommen.“ (README sagt das schon).

- [ ] **Step 1: Tests anpassen/schreiben:**

```python
# tests/test_dashboard.py
ALL = {"kleinanzeigen", "gewobag", "howoge", "inberlinwohnen", "vonovia", "deutschewohnen", "adler"}
# test_health_lists_all_sources: erwartete Menge = ALL | {"collector"}

@pytest.mark.parametrize("source", sorted(ALL))
def test_index_has_config_box_for_every_source(client, source):
    html = client.get("/").get_data(as_text=True)
    el = "config-json" if source == "kleinanzeigen" else f"config-json-{source}"
    assert f'id="{el}"' in html
    assert f"saveConfig('{source}')" in html

def test_index_labels_new_sources(client):
    html = client.get("/").get_data(as_text=True)
    assert "Deutsche Wohnen" in html and "Vonovia" in html and "Adler" in html

# tests/test_config.py
@pytest.mark.parametrize("source", ["vonovia", "deutschewohnen", "adler"])
def test_new_default_configs_are_valid_and_written(tmp_path, source):
    cfg, err = ConfigCache(tmp_path).load(source)
    assert err is None and (tmp_path / CONFIG_FILENAMES[source]).exists()
    s = settings(cfg)
    assert s["searches"][0]["plz"] == DEFAULT_TARGET_PLZ and s["searches"][0]["min_rooms"] == 3
    assert s["interval"] == (600 if source == "adler" else 1050)

def test_every_source_has_label_config_and_module():
    assert set(SOURCE_LABELS) == set(CONFIG_FILENAMES) == set(SOURCES)
```

- [ ] **Step 2: Laufen lassen** → FAIL.
- [ ] **Step 3: Umsetzen** (Registrierung, Konfiguration, Route, Template). Prüfen, dass `test_index_has_inberlinwohnen_config_box` und `test_routes_work_under_a_real_threaded_server` weiter grün sind.
- [ ] **Step 4: Doku:** CLAUDE.md (Quellenliste, Konfigurationsdateien, Abschnitt „Vonovia/Deutsche Wohnen: Zugangsschlüssel“ mit 406-Falle bei unvollständigen Parametern, vom Nutzer am 2026-12-14 ausdrücklich erlaubt, Takt nicht unter etwa 15 Minuten; Adler-Seite; Gebietsfilter `plz`/`min_rooms`/`max_rooms`), README (Quellen, Dateien, Felder `plz`, `min_rooms`, `max_rooms`).
- [ ] **Step 5: Gesamt prüfen** – `python3 -m pytest -q` grün; `python3 -m py_compile app/dashboard.py app/collector/*.py app/collector/sources/*.py`; einmal lokal `cd app && DATA_DIR=$(mktemp -d) python3 -c "from collector.sources import SOURCES; from collector import config; print(sorted(SOURCES))"`.
- [ ] **Step 6: Commit** – `Register landlord sources and render config page from source list`.

### Task 4: Ausrollen (nur Controller, nach Go des Nutzers)

- [ ] **Step 1:** Nutzer fragen. Dann `git checkout main && git merge --ff-only private-vermieter && git push origin main` und `ssh homeserver 'cd /opt/wohnungsmonitor-docker && git pull && docker compose up -d --build'`.
- [ ] **Step 2: Auf dem Server prüfen:** Log zeigt je `[vonovia]`, `[deutschewohnen]`, `[adler]` eine Zeile `… x/y Inserate, z neu` ohne Fehler; `curl -s localhost:5000/api/health` zeigt die drei Quellen `healthy: true`; die drei Konfigurationsdateien existieren in `data/`; Dashboard-Konfigurationsseite zeigt sieben Felder. Ergebnis mit echter Ausgabe berichten.
