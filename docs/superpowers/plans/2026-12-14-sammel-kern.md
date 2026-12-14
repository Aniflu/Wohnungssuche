# Sammel-Kern Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the three JSON-file crawlers with one collector process on SQLite that tracks per-listing state, detects broken sources, and keeps the existing dashboard working.

**Architecture:** New package `app/collector/` with a SQLite `Store`, one module per source behind a common `fetch()` interface, pure time helpers, presence/health logic, and a 30-second tick `Runner`. `app/dashboard.py` becomes a thin Flask layer over `Store`. The old modules keep running untouched until the cutover task switches entrypoint and dashboard together.

**Tech Stack:** Python 3.12, stdlib `sqlite3`, `requests`, `beautifulsoup4`, Flask; `pytest` as dev-only dependency.

**Spec:** `docs/superpowers/specs/2026-12-14-sammel-kern-design.md` — read it first; this plan only records decisions the spec leaves open.

## Global Constraints

- No new runtime dependencies beyond the standard library; `pytest` only in `requirements-dev.txt`.
- kleinanzeigen.de: never reuse a `requests.Session`, never send your own `Accept-Encoding` header (see CLAUDE.md).
- Fetch/parse/filter logic of the three sources moves **unchanged in behavior** (keyword lists, distance regex, Gewobag pagination with `MAX_PAGES = 10` and 2 s page pause, HOWOGE room filter).
- Request pacing stays as today: random 2–6 s pause between searches of one cycle, 3 s between nightly alive checks, interval ±30 %.
- When in doubt, keep data: nothing is marked `gone` in a run that is not `ok`; nothing is deleted except by `Store.prune`.
- Tests never touch the network. Time and sleeping are injected (`now` parameters, `sleep_fn`).
- All timestamps are naive local ISO strings from `datetime.isoformat()` (container runs with `TZ=Europe/Berlin`), as today.
- Listing IDs: `kleinanzeigen-<adid>`, `gewobag-<slug>`, `howoge-<uid>`.
- Work happens on branch `sammel-kern`. `main` stays deployable: old `crawler.py`/`gewobag.py`/`howoge_crawler.py` and `docker-entrypoint.sh` are not modified before Task 12. **No push and no deploy before Task 13, and Task 13's deploy needs the user's explicit go.**
- Code comments and log messages in German, like the existing code.
- Run tests with `python3 -m pytest -q` from the repo root.

## Review Focus

Failure modes the spec implies but does not spell out; each has a test in the named task:

1. **Database busy:** dashboard writes while the collector is inside a transaction → the write waits and succeeds instead of raising `database is locked` (Task 2).
2. **Incomplete listing from a source** (`title`/`price`/`image` is `None` or missing) → stored as empty string, no crash, listing still shown (Task 2).
3. **Clock jump / stale schedule:** `next_due_at` lies far in the future (clock was wrong, or interval was shortened in the config) → source is treated as due instead of sleeping for hours (Task 10).
4. **Search with missing or wrong-typed fields** (kleinanzeigen search without `location_id` and `city_id`, HOWOGE `kiez` as a string, a source module raising unexpectedly) → that search ends as `error` run, the other searches and sources still run (Tasks 5, 7, 10).
5. **Corrupt or half-written legacy file at migration** (`listings.json` is not valid JSON) → file is left in place, an error is logged, the collector starts with an empty database instead of crashing in a loop (Task 11).

---

## File Structure

| File | Responsibility |
|---|---|
| `app/collector/__init__.py` | empty |
| `app/collector/clock.py` | pure time helpers: quiet hours, active minutes, night label, housekeeping due |
| `app/collector/store.py` | SQLite schema and every read/write (listings, runs, source state, problems) |
| `app/collector/config.py` | paths, default configs, validation, last-valid cache, atomic write |
| `app/collector/filters.py` | keyword filters moved from `crawler.py` |
| `app/collector/sources/__init__.py` | `SOURCES` registry |
| `app/collector/sources/base.py` | `FetchResult` |
| `app/collector/sources/kleinanzeigen.py` / `gewobag.py` / `howoge.py` | one source each |
| `app/collector/presence.py` | deciding what is gone (complete cycles, nightly check with control probe) |
| `app/collector/health.py` | problems lifecycle, alert hook, health report |
| `app/collector/runner.py` | tick loop |
| `app/collector/migrate.py` | one-time import of the JSON files |
| `app/collector/__main__.py` | logging setup, wiring, `run_forever()` |
| `app/dashboard.py` | Flask API over `Store` |
| `tests/` | `conftest.py`, one `test_<module>.py` per module, `fixtures/` |

---

### Task 1: Test setup and time helpers

**Files:**
- Create: `requirements-dev.txt` (`-r requirements.txt`, `pytest==8.3.4`), `pytest.ini` (`[pytest]`, `pythonpath = app`, `testpaths = tests`), `app/collector/__init__.py`, `app/collector/clock.py`, `tests/test_clock.py`
- Modify: `.gitignore` (add `.pytest_cache/`)

**Interfaces — Produces** (`quiet` is always `tuple[int, int]`, e.g. `(22, 6)`):
- `in_quiet_hours(now: datetime, quiet) -> bool` — start inclusive, end exclusive; handles windows that wrap midnight and ones that don't; `quiet[0] == quiet[1]` means never quiet.
- `active_minutes_between(start: datetime, end: datetime, quiet) -> float` — minutes between the two instants that lie outside quiet hours; `0.0` if `end <= start`.
- `night_label(now: datetime, quiet) -> str | None` — ISO date of the calendar day on which the running quiet window began; `None` outside quiet hours.
- `housekeeping_due(now: datetime, quiet, hk_hour: int, last_label: str | None) -> bool` — true iff `now` is in quiet hours, `hk_hour` lies inside the window, the current hour is at or after `hk_hour` *measured from the window start* (`(hour - quiet[0]) % 24`), and `night_label(now) != last_label`.

- [ ] **Step 1: Write failing tests** in `tests/test_clock.py`:

```python
Q = (22, 6)
def dt(day, h, m=0): return datetime(2026, 12, day, h, m)

def test_quiet_hours_wraps_midnight():
    assert in_quiet_hours(dt(14, 22), Q) and in_quiet_hours(dt(15, 5, 59), Q)
    assert not in_quiet_hours(dt(15, 6), Q) and not in_quiet_hours(dt(14, 21, 59), Q)

def test_active_minutes_skip_the_night():
    assert active_minutes_between(dt(14, 21, 30), dt(15, 6, 30), Q) == 60.0
    assert active_minutes_between(dt(14, 10), dt(14, 10, 45), Q) == 45.0
    assert active_minutes_between(dt(14, 10), dt(14, 9), Q) == 0.0

def test_night_label_is_the_evening_date():
    assert night_label(dt(14, 23), Q) == "2026-12-14"
    assert night_label(dt(15, 3), Q) == "2026-12-14"
    assert night_label(dt(15, 12), Q) is None

def test_housekeeping_due_once_per_night_and_survives_restart_at_3():
    assert not housekeeping_due(dt(14, 23), Q, 2, None)          # before hk_hour
    assert housekeeping_due(dt(15, 2), Q, 2, None)
    assert housekeeping_due(dt(15, 3, 30), Q, 2, "2026-12-13")   # restart at 3:30, not yet run
    assert not housekeeping_due(dt(15, 3, 30), Q, 2, "2026-12-14")
    assert not housekeeping_due(dt(15, 12), Q, 2, None)          # daytime
    assert not housekeeping_due(dt(15, 3), Q, 12, None)          # hk_hour outside window
    assert housekeeping_due(dt(14, 23, 30), Q, 23, None)         # hk_hour before midnight
```

- [ ] **Step 2:** `python3 -m pip install -r requirements-dev.txt`, run `python3 -m pytest -q` → FAIL (import error).
- [ ] **Step 3:** Implement the four functions in `app/collector/clock.py`. `active_minutes_between` may walk in steps to the next window boundary; no per-minute loop.
- [ ] **Step 4:** `python3 -m pytest -q` → 4 passed.
- [ ] **Step 5:** Commit: `Add test setup and time helpers for the collector`.

---

### Task 2: Store — listings lifecycle

**Files:** Create `app/collector/store.py`, `tests/conftest.py`, `tests/test_store_listings.py`

**Interfaces — Produces:**
- `Store(path: str | Path)` — opens SQLite with `journal_mode=WAL`, `busy_timeout=5000`, `row_factory=sqlite3.Row`, creates the schema if missing. One connection per `Store`; every public method is one transaction. `close()`.
- Table `listings`: `id TEXT PRIMARY KEY, source, title, price, location, description, url, image, search_name, first_seen_at, last_seen_at, status ('active'|'gone'), gone_at, seen_at, hidden_at, missed_runs INTEGER DEFAULT 0`. Index on `(source, status)`.
- `upsert_listings(listings: list[dict], now: datetime) -> int` — returns the number of **new** rows. Input dict keys: `id, source, title, price, location, description, url, image, search_name`; missing or `None` text fields become `""`. Existing row: update the text fields, `last_seen_at`, set `status='active'`, `gone_at=NULL`, `missed_runs=0`; never touch `first_seen_at`, `seen_at`, `hidden_at`. Duplicate IDs within one call count once (first wins for `search_name`).
- `mark_missing(source: str, present_ids: set[str], now: datetime) -> list[str]` — for active rows of `source` not in `present_ids`: `missed_runs += 1`; rows reaching `2` become `gone` with `gone_at=now`. Returns the IDs that became gone.
- `mark_gone(ids: list[str], now: datetime) -> None`
- `active_listings(source: str) -> list[dict]` — all columns, newest `last_seen_at` first (includes hidden ones).
- `visible_listings() -> list[dict]` — `status='active' AND hidden_at IS NULL`, ordered by `first_seen_at` DESC, each dict has the stored text fields plus `found_at` (= `first_seen_at`) and `is_new` (= `seen_at IS NULL`, as bool).
- `mark_all_seen(now) -> int` — sets `seen_at` on visible rows where it is NULL.
- `hide(listing_id: str, now) -> bool` — false if the ID is unknown.
- `is_empty() -> bool` — no rows in `listings`.
- `conftest.py`: fixture `store(tmp_path)` yielding `Store(tmp_path / "t.db")`, and helper `listing(id="kleinanzeigen-1", source="kleinanzeigen", **over) -> dict` with sensible defaults.

- [ ] **Step 1: Write failing tests** (`T0 = datetime(2026,12,14,10)`, `T1 = T0 + 5 min`, …):

```python
def test_new_listing_is_new_and_visible(store):
    assert store.upsert_listings([listing()], T0) == 1
    (row,) = store.visible_listings()
    assert row["is_new"] is True and row["found_at"] == T0.isoformat()

def test_refound_listing_keeps_seen_and_first_seen(store):
    store.upsert_listings([listing(price="1.000 €")], T0); store.mark_all_seen(T0)
    assert store.upsert_listings([listing(price="950 €")], T1) == 0
    (row,) = store.visible_listings()
    assert row["is_new"] is False and row["price"] == "950 €" and row["found_at"] == T0.isoformat()

def test_new_stays_new_across_refinds(store):                      # bug 4
    store.upsert_listings([listing()], T0); store.upsert_listings([listing()], T1)
    assert store.visible_listings()[0]["is_new"] is True

def test_hidden_listing_does_not_come_back(store):                 # bug 2
    store.upsert_listings([listing()], T0)
    assert store.hide("kleinanzeigen-1", T0) is True
    assert store.upsert_listings([listing()], T1) == 0 and store.visible_listings() == []
    assert store.hide("nope", T0) is False

def test_missing_twice_is_gone_and_return_revives(store):
    store.upsert_listings([listing(id="howoge-1", source="howoge")], T0)
    assert store.mark_missing("howoge", set(), T1) == []
    assert store.mark_missing("howoge", set(), T2) == ["howoge-1"]
    assert store.visible_listings() == []
    store.upsert_listings([listing(id="howoge-1", source="howoge")], T3)
    assert len(store.visible_listings()) == 1 and store.visible_listings()[0]["found_at"] == T0.isoformat()

def test_missing_counter_resets_when_seen_again(store):
    store.upsert_listings([listing(id="howoge-1", source="howoge")], T0)
    store.mark_missing("howoge", set(), T1); store.upsert_listings([listing(id="howoge-1", source="howoge")], T2)
    assert store.mark_missing("howoge", set(), T3) == []

def test_mark_missing_only_touches_its_source(store):
    store.upsert_listings([listing()], T0)
    store.mark_missing("howoge", set(), T1); store.mark_missing("howoge", set(), T2)
    assert len(store.visible_listings()) == 1

def test_none_and_missing_fields_become_empty_strings(store):      # Review Focus 2
    store.upsert_listings([{"id": "gewobag-x", "source": "gewobag", "title": None, "search_name": "s"}], T0)
    (row,) = store.visible_listings()
    assert row["title"] == "" and row["price"] == "" and row["image"] == ""

def test_duplicate_ids_in_one_call_count_once(store):
    assert store.upsert_listings([listing(), listing()], T0) == 1

def test_second_connection_can_write_while_first_is_open(tmp_path):  # Review Focus 1
    a, b = Store(tmp_path / "t.db"), Store(tmp_path / "t.db")
    a.upsert_listings([listing()], T0)
    assert b.hide("kleinanzeigen-1", T1) is True and a.visible_listings() == []
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → all pass.
- [ ] **Step 5:** Commit: `Add SQLite store with listing lifecycle`.

---

### Task 3: Store — runs, source state, problems, pruning

**Files:** Modify `app/collector/store.py`; create `tests/test_store_runs.py`

**Interfaces — Produces:**
- Table `runs`: `id INTEGER PK, source, search_name, started_at, duration_ms, outcome ('ok'|'suspect'|'error'), http_status, raw_count, kept_count, new_count, error`. Index on `(source, search_name, started_at)`.
- `record_run(source, search_name, started_at: datetime, duration_ms: int, outcome: str, http_status: int | None, raw_count: int, kept_count: int, new_count: int, error: str | None) -> None`
- `last_run(source, search_name) -> dict | None`, `last_ok_run(source, search_name) -> dict | None`, `first_run(source, search_name) -> dict | None`
- `runs_since(source, search_name, since: datetime) -> int` — count with `started_at > since`.
- Table `source_state`: `source PK, next_due_at, last_housekeeping_label`. `get_state(source) -> dict` (keys present with `None` if no row), `set_state(source, **fields) -> None` (upsert, only the given fields).
- Table `problems`: `source, kind ('fetch'|'config'|'housekeeping'), subject (TEXT, '' if none), since, detail, last_alert_at, PRIMARY KEY (source, kind, subject)`.
- `open_problem(source, kind, subject, detail, now) -> bool` — true if newly created; an existing one only gets its `detail` updated (`since` stays).
- `close_problem(source, kind, subject) -> bool` — true if one was removed.
- `problems(source: str | None = None) -> list[dict]`, `mark_alerted(source, kind, subject, now) -> None`
- `prune(now: datetime) -> tuple[int, int]` — deletes runs with `started_at` older than 14 days and listings with `status='gone'` and `gone_at` older than 30 days; returns `(runs_deleted, listings_deleted)`.

- [ ] **Step 1: Write failing tests:** `test_last_ok_run_ignores_errors`, `test_runs_since_counts_only_later_runs`, `test_state_upsert_keeps_other_fields` (set `next_due_at`, then `last_housekeeping_label`; both present), `test_open_problem_is_idempotent_and_keeps_since` (second `open_problem` returns `False`, `since` unchanged, `detail` updated), `test_close_problem_reports_whether_it_existed`, `test_problems_are_keyed_by_subject` (two fetch problems for two searches coexist; closing one leaves the other), `test_prune_removes_old_runs_and_long_gone_listings` (run 15 days old deleted, 13 days kept; listing gone 31 days deleted, gone 29 days kept, **hidden active listing kept**).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5:** Commit: `Add run history, source state and problems to the store`.

---

### Task 4: Configuration — validation, last-valid cache, atomic write

**Files:** Create `app/collector/config.py`, `tests/test_config.py`

**Interfaces — Produces:**
- `DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))`, `DB_FILE = DATA_DIR / "wohnungsmonitor.db"`, `LOG_FILE = DATA_DIR / "crawler.log"`.
- `CONFIG_FILENAMES = {"kleinanzeigen": "config.json", "gewobag": "gewobag_config.json", "howoge": "howoge_config.json"}`.
- `DEFAULT_CONFIGS: dict[str, dict]` — copy the three defaults verbatim from `crawler.py` (`DEFAULT_CONFIG`, `DEFAULT_GEWOBAG_CONFIG`) and `howoge_crawler.py` (`DEFAULT_CONFIG`), minus `max_listings_stored` and `user_agent`.
- `validate_config(cfg: object) -> str | None` — German error text or `None`. Rejects: not a dict; `searches` missing or not a list; a search that is not a dict or has no non-empty string `name`; **duplicate search names** (they key runs and problems); `check_interval_seconds` present but not a number ≥ 60; `quiet_hours` present but not a list of two ints 0–23; `housekeeping_hour` present but not an int 0–23.
- `write_config_atomic(path: Path, cfg: dict) -> None` — write to `path.with_suffix(".tmp")` then `os.replace`.
- `class ConfigCache(data_dir: Path)`: `load(source: str) -> tuple[dict, str | None]` — reads and validates the file; creates it from `DEFAULT_CONFIGS` if missing; on invalid JSON or failed validation returns the **last valid** config for that source (the default if there never was one) plus the error text; on success returns `(cfg, None)`.
- `settings(cfg: dict) -> dict` with keys `interval` (`check_interval_seconds`, default 300), `quiet` (tuple from `quiet_hours`, default `(22, 6)`), `hk_hour` (`housekeeping_hour`, default 2), `searches` (list).
- Decision: a `config.json` search with `"source": "gewobag"` (legacy) is **not** dispatched any more; `settings()` drops such entries and `ConfigCache.load` logs one warning per load that names the search. The live config has none.

- [ ] **Step 1: Write failing tests:** `test_valid_live_configs_pass` (the three configs from the spec's server, pasted as literals), `test_validation_messages` (parametrized: `[]`, `None`, `{}`, `{"searches": {}}`, `{"searches": [{}]}`, `{"searches": [{"name": "a"}, {"name": "a"}]}`, `{"searches": [], "check_interval_seconds": 5}`, `{"searches": [], "quiet_hours": [22]}` → each returns a non-empty string), `test_missing_file_is_created_from_default`, `test_invalid_json_returns_last_valid_and_error` (load valid → overwrite file with `{"searches": [` → second load returns the first config and an error), `test_invalid_without_history_falls_back_to_default`, `test_recovers_when_file_is_fixed`, `test_atomic_write_leaves_no_tmp_file`, `test_settings_defaults` (empty-searches config → `interval == 300`, `quiet == (22, 6)`, `hk_hour == 2`), `test_legacy_gewobag_entry_in_config_json_is_dropped`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5:** Commit: `Add validated configuration loading for the collector`.

---

### Task 5: Source interface and kleinanzeigen

**Files:**
- Create: `app/collector/sources/__init__.py`, `app/collector/sources/base.py`, `app/collector/sources/kleinanzeigen.py`, `app/collector/filters.py`, `tests/test_source_kleinanzeigen.py`, `tests/fixtures/kleinanzeigen_results.html`, `tests/fixtures/kleinanzeigen_detail_alive.html`
- Read (do not modify): `app/crawler.py`

**Interfaces — Produces:**
- `base.FetchResult` (dataclass): `listings: list[dict]`, `raw_count: int`, `http_status: int | None`, `page_ok: bool`, `error: str | None = None`; property `outcome -> str`: `"error"` if `error` is set, else `"ok"` if `http_status == 200 and page_ok`, else `"suspect"`. Classmethod `FetchResult.failed(error: str, http_status: int | None = None)`.
- Every source module exposes `NAME: str`, `INVENTORY_MODE: "complete" | "partial"`, `parse(text: str, search: dict) -> tuple[list[dict], int, bool]` (listings **after** own filters, raw count before them, `page_ok`), and `fetch(search: dict) -> FetchResult` which **never raises** (any exception → `FetchResult.failed(...)`, with the HTTP status when there is one).
- `filters.py`: `DEFAULT_EXCLUDE_KEYWORDS`, `DEFAULT_EXCLUDE_TITLE_KEYWORDS`, `matched_exclude_keyword(listing, search) -> str | None`, `apply_keyword_filter(listings, search) -> list` — moved verbatim from `crawler.py` (drop the `log_prefix` parameter; log filtered titles at DEBUG).
- `kleinanzeigen`: `NAME = "kleinanzeigen"`, `INVENTORY_MODE = "partial"`, `build_url(search) -> str` (verbatim; raises `ValueError("Suche braucht location_id oder city_id")` when both are missing), `parse` (the current `parse_listings` logic incl. dedup, then keyword filter, then the `max_distance_km` filter; IDs prefixed `kleinanzeigen-`; `page_ok = raw_count > 0`), `fetch`, and `check_alive(listing: dict) -> "alive" | "gone" | "unknown"` (verbatim logic from `check_listing_alive`, taking `listing["url"]`).
- `sources/__init__.py`: `SOURCES: dict[str, module]` — starts with kleinanzeigen only; Tasks 6 and 7 add theirs.

- [ ] **Step 1: Capture fixtures.** Fetch one live result page with the headers from `crawler.fetch_search` (URL: `https://www.kleinanzeigen.de/s-wohnung-mieten/10437/c203l3491r5+wohnung_mieten.zimmer_d:3%2C5+wohnung_mieten.swap_s:nein`). With BeautifulSoup keep `<html>`/`<body>` and the first 6 `article[data-adid]` elements **including one that appears twice** (a "TOP" ad; if the page has none, duplicate one article by hand), strip all `<script>`/`<style>`, save as `kleinanzeigen_results.html` (target < 60 KB). Fetch one listing's detail page and save only a minimal document that still contains the `pageType` marker line as `kleinanzeigen_detail_alive.html`. Record in a comment at the top of the test file the capture date.
- [ ] **Step 2: Write failing tests:**

```python
SEARCH = {"name": "S", "location_id": "3491", "postal_code": "10437", "min_rooms": 3, "max_rooms": 5,
          "exclude_keywords": [], "exclude_title_keywords": []}

def test_parse_reads_all_fields_from_current_layout():
    listings, raw, ok = kleinanzeigen.parse(FIXTURE, SEARCH)
    assert ok and raw == 5 and len(listings) == 5            # 6 articles, one duplicate
    for l in listings:
        assert l["id"].startswith("kleinanzeigen-") and l["source"] == "kleinanzeigen"
        assert l["title"] and l["url"].startswith("https://www.kleinanzeigen.de/s-anzeige/")
        assert re.fullmatch(r"[\d.,]+\s*€(\s*VB)?", l["price"]) and re.match(r"\d{5} ", l["location"])
        assert l["search_name"] == "S"

def test_raw_count_is_before_filters_and_distance_filter_applies():
    listings, raw, ok = kleinanzeigen.parse(FIXTURE, {**SEARCH, "max_distance_km": 0})
    assert listings == [] and raw == 5 and ok

def test_garbage_and_foreign_pages_are_not_page_ok():
    assert kleinanzeigen.parse("\x8b\x1f\x00garbage", SEARCH) == ([], 0, False)
    assert kleinanzeigen.parse("<html><body><h1>Zugriff verweigert</h1></body></html>", SEARCH) == ([], 0, False)

def test_default_keyword_filter_still_applies():
    s = {k: v for k, v in SEARCH.items() if not k.startswith("exclude")}
    html = FIXTURE.replace(FIRST_TITLE, "Zwischenmiete 3 Zimmer")   # FIRST_TITLE read from the fixture
    listings, raw, _ = kleinanzeigen.parse(html, s)
    assert raw == 5 and len(listings) < 5

def test_fetch_never_raises(monkeypatch):                            # Review Focus 4
    assert kleinanzeigen.fetch({"name": "ohne Ort"}).outcome == "error"
    monkeypatch.setattr(kleinanzeigen.requests, "get", raises(requests.ConnectionError("x")))
    assert kleinanzeigen.fetch(SEARCH).outcome == "error"
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=200, text="<html></html>"))
    r = kleinanzeigen.fetch(SEARCH); assert r.outcome == "suspect" and r.http_status == 200
    monkeypatch.setattr(kleinanzeigen.requests, "get", returns(status=503, text=""))
    r = kleinanzeigen.fetch(SEARCH); assert r.outcome == "error" and r.http_status == 503

def test_fetch_sends_no_accept_encoding_and_no_session(monkeypatch):
    seen = capture_get(monkeypatch, kleinanzeigen, text=FIXTURE)
    kleinanzeigen.fetch(SEARCH)
    assert "Accept-Encoding" not in seen["headers"]

def test_check_alive(monkeypatch):     # alive: 200 + marker + no redirect; gone: 404; gone: redirect without marker; unknown: network error, 500
    ...
```

Put the small `returns`/`raises`/`capture_get` fakes in `tests/conftest.py` (a fake response needs `status_code`, `text`, `url`, `history`, `json()`, `raise_for_status()`).

- [ ] **Step 3:** Run → FAIL. **Step 4:** Implement by moving code; `crawler.py` stays as is. **Step 5:** Run → pass.
- [ ] **Step 6:** Commit: `Add source interface and kleinanzeigen source`.

---

### Task 6: Gewobag source

**Files:** Create `app/collector/sources/gewobag.py`, `tests/test_source_gewobag.py`, `tests/fixtures/gewobag_results.html`, `tests/fixtures/gewobag_empty.html`; modify `app/collector/sources/__init__.py`. Read: `app/gewobag.py`.

**Interfaces — Produces:** `NAME = "gewobag"`, `INVENTORY_MODE = "complete"`, `build_url(search)`, `parse(text, search)`, `fetch(search)` (follows pagination exactly as today; `raw_count` and listings are summed over all pages; `page_ok` is true only if **every** fetched page was ok; a failing later page makes the whole result `error` — a partial stock must never count as a complete cycle). No `check_alive` (complete sources don't need it).

- [ ] **Step 1: Capture fixtures.** Fetch the live search URL (see `gewobag.build_gewobag_url` with the default search) and one with `zimmer_von=9` (no hits). The marker is fixed: `PAGE_MARKER = "form.rental-form"` — the rental filter form. Probed on 2026-12-14 from the server: present on a result page with hits and on one with zero hits, absent from the gewobag.de homepage. Trim both pages to that form plus up to 3 `article.gw-offer`, no scripts/styles. If the live result page has fewer than 3 offers, drop the district filter for the capture.
- [ ] **Step 2: Write failing tests:** `test_parse_reads_fields` (IDs start with `gewobag-`, `source == "gewobag"`, title/url/location non-empty, `raw == len(listings) == 3`, `ok`), `test_empty_result_page_is_ok_with_zero_listings` (`([], 0, True)`), `test_foreign_page_and_garbage_are_not_ok`, `test_exclude_keywords_reduce_kept_but_not_raw`, `test_fetch_follows_pagination` (fake `get` returning page 1 with a `a.next.page-numbers` link, then page 2 without; result has listings of both; `sleep` patched), `test_failing_second_page_is_error_not_partial`, `test_fetch_never_raises`.
- [ ] **Step 3:** Run → FAIL. **Step 4:** Implement; register in `SOURCES`. **Step 5:** Run → pass.
- [ ] **Step 6:** Commit: `Add Gewobag source`.

---

### Task 7: HOWOGE source

**Files:** Create `app/collector/sources/howoge.py`, `tests/test_source_howoge.py`, `tests/fixtures/howoge_immolist.json`; modify `app/collector/sources/__init__.py`. Read: `app/howoge_crawler.py`.

**Interfaces — Produces:** `NAME = "howoge"`, `INVENTORY_MODE = "complete"`, `parse(text: str, search: dict)` (takes the response **text**; `page_ok` = valid JSON object containing key `immoobjects` with a list; `raw_count` = length of that list; listings filtered by `min_rooms`/`max_rooms` as today), `fetch(search)` (one request with `kiez`/`wbs` as today; no separate unfiltered request).

- [ ] **Step 1:** Capture the live JSON for `kiez=[Friedrichshain-Kreuzberg, Mitte, Pankow]`, `wbs=nein`; keep up to 4 objects with differing `rooms`; save as fixture.
- [ ] **Step 2: Write failing tests:** `test_parse_filters_rooms_locally` (`min_rooms`/`max_rooms` chosen from the fixture so that kept < raw), `test_fields_and_absolute_urls` (IDs `howoge-<uid>`, `url` and `image` start with `https://www.howoge.de`), `test_empty_stock_is_ok` (`'{"immoobjects": []}'` → `([], 0, True)`), `test_html_or_other_json_is_not_ok` (`"<html>"`, `'{"error": 1}'`, `'[]'` → `([], 0, False)`), `test_objects_without_uid_or_rooms_are_skipped`, `test_kiez_as_string_and_fetch_errors_never_raise` (Review Focus 4: `fetch({"name": "x", "kiez": "Mitte"})` with a faked `get` returns a `FetchResult`, not an exception; `ConnectionError` → `error`).
- [ ] **Step 3:** Run → FAIL. **Step 4:** Implement; register. **Step 5:** Run → pass.
- [ ] **Step 6:** Commit: `Add HOWOGE source`.

---

### Task 8: Presence — what counts as gone

**Files:** Create `app/collector/presence.py`, `tests/test_presence.py`

**Interfaces:**
- Consumes: `Store.mark_missing`, `Store.mark_gone`, `Store.active_listings`, `Store.open_problem`/`close_problem` (Tasks 2–3), `FetchResult.outcome` (Task 5), `clock.active_minutes_between` (Task 1).
- Produces:
  - `apply_complete_cycle(store, source: str, results: list[FetchResult], now) -> list[str]` — if **every** result has `outcome == "ok"` (an empty list counts as all-ok: source without searches), calls `store.mark_missing(source, ids of all listings in results, now)` and returns its result; otherwise returns `[]` and changes nothing.
  - `HousekeepingResult` (dataclass): `reliable: bool`, `checked: int`, `gone_ids: list[str]`, `reason: str | None`.
  - `run_housekeeping(store, source: str, check_alive, now, quiet, sleep_fn=time.sleep) -> HousekeepingResult` with constants `CONTROL_COUNT = 3`, `CONTROL_MAX_ACTIVE_MINUTES = 180`, `PAUSE_SECONDS = 3`. Controls = up to 3 active listings of the source whose `last_seen_at` is at most 180 **active** minutes before `now`, newest first. Check the controls first. No control → `reliable=False`, `reason="keine Kontrollanzeige"`. Any control not `alive` → `reliable=False`, `reason` naming the control ID and its status. In both unreliable cases: check nothing else, mark nothing, `store.open_problem(source, "housekeeping", "", reason, now)`. Otherwise check every remaining active listing (including hidden ones), `mark_gone` those reported `gone`, `close_problem(source, "housekeeping", "")`. `unknown` stays active. `sleep_fn(3)` between any two checks. An exception from `check_alive` counts as `unknown`.

- [ ] **Step 1: Write failing tests:**

```python
def ok(*ids):  return FetchResult([listing(id=i, source="howoge") for i in ids], len(ids), 200, True)
ERR = FetchResult.failed("boom"); SUSPECT = FetchResult([], 0, 200, False)

def test_complete_needs_two_full_cycles(store): ...        # a,b stored; cycle [ok("a")] twice → second returns ["howoge-b"]
def test_error_or_suspect_cycle_marks_nothing(store): ...  # [ok("a"), ERR] and [SUSPECT] any number of times → []
def test_broken_cycle_does_not_reset_or_advance_counter(store): ...  # miss, ERR-cycle, miss → gone on the 2nd full cycle
def test_overlapping_searches_do_not_flap(store): ...      # a only in search 2's result → never missed
def test_source_without_searches_expires_its_listings(store): ...    # apply_complete_cycle(store, "howoge", [], t) twice → gone

def test_housekeeping_trusts_results_when_controls_are_alive(store):
    # 10 old listings + 2 seen 20 active minutes ago; checker: controls alive, 8 of the old ones gone
    r = run_housekeeping(store, "kleinanzeigen", checker, NIGHT, Q, sleep_fn=lambda s: None)
    assert r.reliable and len(r.gone_ids) == 8            # 80 % gone is fine: no 30 % brake (bug 6)
    assert store.problems("kleinanzeigen") == []

def test_housekeeping_marks_nothing_when_a_control_looks_gone(store):
    # same data; checker says gone for everything (IP block)
    r = run_housekeeping(...); assert not r.reliable and r.gone_ids == [] and r.checked == 1
    assert store.problems("kleinanzeigen")[0]["kind"] == "housekeeping"
    assert len(store.active_listings("kleinanzeigen")) == 12

def test_housekeeping_without_control_is_unreliable(store): ...       # only listings last seen yesterday
def test_evening_listing_counts_as_control_at_2am(store): ...         # last_seen 21:50, now 02:00 → 10 active minutes
def test_reliable_run_closes_an_open_housekeeping_problem(store): ...
def test_unknown_and_raising_checker_keep_the_listing(store): ...
def test_hidden_listings_are_checked_too(store): ...
def test_pause_between_checks(store): ...                             # sleep_fn called with 3, len(calls) == checks - 1
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5:** Commit: `Add presence logic with control probe for nightly checks`.

---

### Task 9: Health — problems lifecycle and report

**Files:** Create `app/collector/health.py`, `tests/test_health.py`

**Interfaces:**
- Consumes: Store run/problem methods (Task 3), `clock.active_minutes_between`.
- Produces (constants `FETCH_MAX_ACTIVE_MINUTES = 30`, `FETCH_MIN_ATTEMPTS = 3`, `ALERT_REPEAT_HOURS = 24`):
  - `evaluate_fetch(store, source, search_name, now, quiet) -> None` — call after each recorded run. Last run `ok` → `close_problem(source, "fetch", search_name)`. Otherwise baseline = `started_at` of the last ok run, or of the first run ever if there is none; open a `fetch` problem iff `active_minutes_between(baseline, now, quiet) > 30` **and** `runs_since(source, search_name, baseline) >= 3`. `detail` = German one-liner from the last run: its `error`, or for `suspect` `"Antwort ohne erkennbare Trefferseite (HTTP 200, 0 Rohtreffer)"`.
  - `sync_searches(store, source, search_names: list[str]) -> None` — closes `fetch` problems whose subject is not in the list.
  - `set_config_problem(store, source, error: str | None, now) -> None` — opens (`detail="Config ungültig: <error>"`) or closes the `config` problem.
  - `alert(text: str) -> None` — the deferred hook: logs at WARNING with prefix `[ALARM]`. Nothing else.
  - `send_alerts(store, now) -> int` — for each problem with `last_alert_at` NULL or older than 24 h: `alert(...)` with source, kind, subject, detail; `mark_alerted`; returns how many.
  - `report(store, searches_by_source: dict[str, list[str]]) -> dict` — `{source: {"healthy": bool, "problems": [{"kind","subject","since","detail"}], "searches": [{"name","last_run_at","last_outcome","last_ok_at","last_raw_count","last_error"}]}}`; every key of `searches_by_source` appears even without runs (`healthy: True`, fields `None`).
- Opening and closing a problem is logged here (WARNING on open, INFO on close) — use the bool returned by the store so each transition is logged once.

- [ ] **Step 1: Write failing tests:** `test_single_failure_opens_nothing`, `test_three_failures_over_30_active_minutes_open_fetch_problem`, `test_three_failures_within_20_minutes_open_nothing`, `test_night_does_not_count` (ok at 21:55, errors at 06:01, 06:06, 06:11 → 16 active minutes → nothing; a further error at 06:30 → problem), `test_ok_run_closes_problem`, `test_never_ok_search_uses_first_run_as_baseline`, `test_problems_are_per_search` (search A broken, B fine → problem only for A; report says source not healthy), `test_removed_search_closes_its_problem`, `test_ok_fetch_does_not_close_config_or_housekeeping_problem`, `test_config_problem_opens_and_closes`, `test_alert_once_then_again_after_24h` (patch `health.alert`; `send_alerts` → 1, immediately again → 0, 25 h later → 1), `test_report_shape_for_source_without_runs`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5:** Commit: `Add per-search health tracking and alert hook`.

---

### Task 10: Runner — the tick loop

**Files:** Create `app/collector/runner.py`, `tests/test_runner.py`

**Interfaces:**
- Consumes: everything from Tasks 1–9.
- Produces: `Runner(store, sources: dict[str, module], config_cache, *, now_fn=datetime.now, sleep_fn=time.sleep, rng=random)` with constant `TICK_SECONDS = 30`:
  - `tick() -> None` — for each source, **inside its own `try/except Exception`** (log with `log.exception`, continue with the next source):
    1. `cfg, err = config_cache.load(name)`; `health.set_config_problem(...)`; `s = config.settings(cfg)`; `health.sync_searches(...)`.
    2. If `clock.in_quiet_hours(now, s["quiet"])`: for `INVENTORY_MODE == "partial"` sources, if `clock.housekeeping_due(now, s["quiet"], s["hk_hour"], state["last_housekeeping_label"])` → `presence.run_housekeeping(...)`, then `set_state(last_housekeeping_label=night_label)` (also when unreliable — one attempt per night). No fetch in quiet hours.
    3. Else if due → `run_cycle(name, s)`. Due means: `next_due_at` is `None`, or `<= now`, or **more than `2 * interval` seconds in the future** (Review Focus 3).
  - After all sources: `health.send_alerts(store, now)`, `store.prune(now)`.
  - `run_cycle(name, s) -> None` — for each search: `started = now_fn()`, `result = module.fetch(search)` (wrap in `try/except` too → `FetchResult.failed(repr(e))`), `new = store.upsert_listings(result.listings, now)` **only if `outcome == "ok"`**, `store.record_run(...)`, `health.evaluate_fetch(...)`, log one INFO line `[<source>] [<search>] <kept>/<raw> Inserate, <new> neu` (WARNING with the error for non-ok), then `sleep_fn(rng.uniform(2, 6))` between searches. After the loop: complete sources → `presence.apply_complete_cycle(...)` and log each gone ID; then `set_state(next_due_at = now + interval * (1 + rng.uniform(-0.3, 0.3)))`.
  - `run_forever() -> None` — `while True: tick(); sleep_fn(TICK_SECONDS)`; a failing `tick()` is logged and the loop continues.
- Every log line of a source carries the prefix `[<source>]` (Task 12's log filter relies on it).

- [ ] **Step 1: Write failing tests** with a `FakeClock` (settable `now`, `sleep` advances it), fake source modules (`NAME`, `INVENTORY_MODE`, `fetch` returning queued results, optional `check_alive`), and a stub config cache returning dict configs:

```python
def test_first_tick_fetches_and_schedules_next_run(): ...     # next_due_at within interval ±30 %
def test_not_due_means_no_fetch(): ...
def test_overdue_after_restart_fetches_immediately(): ...     # state.next_due_at 2 h ago
def test_far_future_next_due_is_treated_as_due(): ...         # Review Focus 3: next_due_at = now + 3 days
def test_no_fetch_in_quiet_hours_and_fetch_resumes_at_six(): ...
def test_restart_at_3am_runs_housekeeping_once_then_waits_for_6(): ...   # bug 1: ticks at 03:00, 03:01 → check_alive calls only in the first; tick at 06:00 fetches
def test_housekeeping_runs_once_per_night_even_if_unreliable(): ...
def test_complete_source_gets_no_nightly_check(): ...
def test_crashing_source_does_not_stop_the_others(): ...      # source A's fetch raises RuntimeError → B still fetched, A's run recorded as error (Review Focus 4)
def test_failed_run_stores_no_listings(): ...                 # suspect result carrying listings → nothing upserted
def test_invalid_config_keeps_collecting_and_opens_config_problem(): ...  # cache returns (last_valid, "kaputt")
def test_complete_source_expires_missing_listing_after_two_cycles(): ...
def test_pause_between_searches_is_2_to_6_seconds(): ...
def test_run_forever_survives_a_failing_tick(): ...           # tick patched to raise once, then stop via a sentinel exception from sleep_fn
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5:** Commit: `Add collector runner with per-source isolation`.

---

### Task 11: Legacy import and process entry point

**Files:** Create `app/collector/migrate.py`, `app/collector/__main__.py`, `tests/test_migrate.py`

**Interfaces — Produces:**
- `migrate_legacy(store, data_dir: Path, now: datetime) -> int | None` — returns `None` (and does nothing) unless `store.is_empty()`. Reads `listings.json` and `howoge_listings.json` if present. Per entry: `source` from the entry, default `"kleinanzeigen"`; kleinanzeigen IDs get the `kleinanzeigen-` prefix (others unchanged); `first_seen_at = last_seen_at = found_at` (fallback `now`); `seen_at = found_at` if `is_new` is falsy, else NULL. Needs one extra store method, add it here: `Store.import_listing(row: dict) -> None` taking explicit `first_seen_at`/`last_seen_at`/`seen_at`. After a file was imported **completely**, rename it to `<name>.migrated`. A file that is not valid JSON or not a list is left in place, logged at ERROR, and does not stop the other file or the start (Review Focus 5). Returns the number imported and logs it.
- `__main__.py`: `setup_logging()` — root logger INFO, format `%(asctime)s [%(levelname)s] %(message)s`, `RotatingFileHandler(LOG_FILE, maxBytes=5_000_000, backupCount=3, encoding="utf-8")` plus `StreamHandler`; `main()` — mkdir `DATA_DIR`, open `Store(DB_FILE)`, `migrate_legacy`, build `Runner(store, SOURCES, ConfigCache(DATA_DIR))`, `run_forever()`.

- [ ] **Step 1: Write failing tests:** `test_imports_both_files_and_renames_them` (kleinanzeigen entry `id "123"`, `is_new False` → row `kleinanzeigen-123`, not new, `found_at` preserved; entry without `source` → kleinanzeigen; gewobag and howoge IDs unchanged; both files now end in `.migrated`), `test_new_entries_stay_new`, `test_runs_only_on_empty_store` (second call returns `None`), `test_missing_files_are_fine` (returns `0`), `test_corrupt_file_is_left_alone_and_other_file_still_imports` (Review Focus 5), `test_imported_kleinanzeigen_listing_is_refound_not_duplicated` (after import, `upsert_listings([listing(id="kleinanzeigen-123")], now)` returns `0`).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Smoke run** (network, real sources, throwaway data dir):
  `cd app && DATA_DIR=/tmp/wm-smoke timeout 60 python3 -m collector` — expected in the output (outside 22–6 h): one line per source with `Inserate`, no traceback; `sqlite3 /tmp/wm-smoke/wohnungsmonitor.db "select source, count(*) from listings group by 1; select source, outcome, raw_count from runs"` shows three `ok` runs. If run during quiet hours, set `"quiet_hours": [0, 0]` in the three generated config files and repeat.
- [ ] **Step 6:** Commit: `Add legacy import and collector entry point`.

---

### Task 12: Cutover — dashboard on the store, entrypoint on the collector

**Files:**
- Modify: `app/dashboard.py` (rewrite), `docker-entrypoint.sh`, `app/templates/index.html` (`saveConfig()` only, currently around lines 737–748)
- Create: `tests/test_dashboard.py`

**Interfaces:**
- Consumes: `Store`, `ConfigCache`, `validate_config`, `write_config_atomic`, `CONFIG_FILENAMES`, `health.report`.
- Produces: `create_app(data_dir: Path) -> Flask` (opens its own `Store` on `data_dir / "wohnungsmonitor.db"`); module bottom keeps `app.run(host="0.0.0.0", port=5000, debug=False)` under `__main__` using `config.DATA_DIR`.
  - `GET /api/listings` — `store.visible_listings()` with the existing `search`, `new=1`, `q` filters. Response objects keep the keys `id, title, price, location, description, url, image, search_name, source, found_at, is_new`.
  - `GET /api/stats` — same four keys as today, computed from visible listings.
  - `POST /api/mark_seen` → `mark_all_seen`; `DELETE /api/delete/<id>` → `hide` (always `{"ok": true}`).
  - `GET /api/config?source=` — unchanged behavior. `POST` — `validate_config` on the body; on error **HTTP 400** `{"ok": false, "error": "<text>"}` and nothing written; else `write_config_atomic`.
  - `GET /api/log?source=` — last 200 lines of `crawler.log`, newest first; with `source` given, only lines containing `[<source>]`. Without `source`: all lines.
  - `GET /api/health` — `health.report(...)` with the search names from the three current configs.
- `docker-entrypoint.sh`: two processes — `cd /app/app && python -m collector &` and `python /app/app/dashboard.py &`; drop the HOWOGE process and its PID from every `kill`/`wait`/`while` line; update the comments.
- `index.html` `saveConfig()`: read the response; if `!r.ok` show `alert('Nicht gespeichert: ' + (body.error || r.status))`; on success show `alert('✓ Gespeichert!')`. No other change to the file.

- [ ] **Step 1: Write failing tests** with Flask's test client on a `tmp_path` data dir: `test_listings_shape_and_order` (keys as above, newest `found_at` first, `is_new` bool), `test_hidden_and_gone_are_not_listed`, `test_filters_search_new_q`, `test_delete_hides_and_listing_stays_away_after_refind`, `test_mark_seen`, `test_stats_keys` (`total`, `new`, `searches`, `last_found`), `test_config_roundtrip_per_source`, `test_invalid_config_post_is_rejected_with_400_and_file_untouched` (bodies `[]`, `null`, `{"searches": [{}]}`), `test_log_filter_by_source` (file with `[howoge]` and `[kleinanzeigen]` lines), `test_health_lists_all_three_sources`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement the three file changes. **Step 4:** `python3 -m pytest -q` → all pass; `sh -n docker-entrypoint.sh` → no output.
- [ ] **Step 5: Container check** (needs Docker; if unavailable locally, say so in the task report and leave it to Task 13's server check): `mkdir -p /tmp/wm-data && cp` a sample `listings.json` with two entries into it, `docker build -t wm-test . && docker run --rm -d --name wm-test -p 5055:5000 -e TZ=Europe/Berlin -v /tmp/wm-data:/data wm-test`, then `curl -s localhost:5055/api/health` (three sources) and `curl -s localhost:5055/api/listings` (contains the two imported entries); `docker stop wm-test`.
- [ ] **Step 6:** Commit: `Switch dashboard and entrypoint to the collector`.

---

### Task 13: Remove the old crawlers, rewrite docs, deploy

**Files:**
- Delete: `app/crawler.py`, `app/gewobag.py`, `app/howoge_crawler.py`
- Modify: `CLAUDE.md`, `README.md`, `.dockerignore` (add `tests/`, `docs/`, `requirements-dev.txt`, `pytest.ini`)

- [ ] **Step 1:** Delete the three modules; `grep -rn "import crawler\|from gewobag\|howoge_crawler" app tests` → no hits; `python3 -m pytest -q` → all pass.
- [ ] **Step 2:** Rewrite `CLAUDE.md`'s Architecture, data-files and Commands sections for the new layout: two processes, `app/collector/` module map (the table above), the tables and what each state means, how a source plugs in (`NAME`, `INVENTORY_MODE`, `parse`, `fetch`, optional `check_alive`, `PAGE_MARKER` idea), the health rules with their numbers, the control probe, `python3 -m pytest -q`, local run `cd app && DATA_DIR=../data python3 -m collector`. **Keep** the sections on kleinanzeigen bot protection, parsing by structure, the two silent-failure lessons, the filter stages and the Deployment section; delete "Two different multi-source patterns" and the legacy `source` dispatch text. Update `README.md`: project structure, data files, housekeeping description, remove `max_listings_stored`/`user_agent` from the example, add `/api/health` and how to read it, correct "restart after config change" to "wird beim nächsten Durchlauf übernommen".
- [ ] **Step 3:** Commit: `Remove legacy crawlers and document the collector`.
- [ ] **Step 4: Stop and ask the user for the go to deploy.** Then, and only then:
  `git checkout main && git merge --ff-only sammel-kern && git push origin main` and
  `ssh homeserver 'cd /opt/wohnungsmonitor-docker && cp data/listings.json data/listings.json.pre-kern && cp data/howoge_listings.json data/howoge_listings.json.pre-kern && git pull && docker compose up -d --build'`.
- [ ] **Step 5: Verify on the server** (during active hours): the log contains the import message with the count; `curl -s localhost:5000/api/health` shows three sources, each `healthy: true` after its first cycle; `curl -s localhost:5000/api/listings | python3 -c "import json,sys; print(len(json.load(sys.stdin)))"` is at least the number of entries before the deploy; `data/listings.json.migrated` exists; after ~15 minutes `sqlite3`-free check via `docker exec wohnungsmonitor python3 -c "import sqlite3; print(sqlite3.connect('/data/wohnungsmonitor.db').execute('select source, outcome, count(*) from runs group by 1,2').fetchall())"` shows only `ok` runs. Report the actual output to the user. Rollback if needed: `git revert` the merge range, redeploy, rename the `.pre-kern` files back.
