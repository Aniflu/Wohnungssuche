# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Wohnungsmonitor: an apartment-listing collector (kleinanzeigen.de + gewobag.de + howoge.de + inberlinwohnen.de + vonovia.de + deutsche-wohnen.com + adler-group.com) with a Flask web dashboard, meant to run as a single Docker container on a home server. Tests: `python3 -m pytest -q` (no network, time and sleeping are injected). No build step, no linter configured.

Design reference: `docs/superpowers/specs/2026-12-14-sammel-kern-design.md` (the "Sammel-Kern" design this layout implements) and the plan next to it under `docs/superpowers/plans/`.

## Architecture

Two long-running Python processes started by `docker-entrypoint.sh` inside one container, sharing one SQLite database on the volume (`/data`, mounted from `./data` via `docker-compose.yml`):

- **Collector** (`cd /app/app && python -m collector`, package `app/collector/`) — polls all seven sources, stores listings, tracks per-source health, runs the nightly presence check. Every source run happens inside its own `try/except` in `Runner.tick()`, so a failing source or an invalid config never stops the others or kills the process.
- **Dashboard** (`app/dashboard.py`) — Flask app on `:5000`, serves `app/templates/index.html` and a small JSON API (`/api/listings`, `/api/stats`, `/api/mark_seen`, `/api/delete/<id>`, `/api/config`, `/api/log`, `/api/health`) as a thin layer over `Store`. No auth — meant for local network only. `/api/config` and `/api/log` take an optional `?source=` (`kleinanzeigen` (default), `gewobag`, `howoge`, `inberlinwohnen`, `vonovia`, `deutschewohnen`, `adler`); `/api/config` POST validates and rejects invalid configs with HTTP 400; `/api/log?source=` filters the shared log by the `[source]` prefix.

The entrypoint stops the whole container when either process dies, so Docker restarts both.

### Module map (`app/collector/`)

| File | Responsibility |
|---|---|
| `__main__.py` | logging setup (shared rotating `crawler.log`, 5 MB x 3), one-time legacy import, wiring, `Runner.run_forever()` |
| `runner.py` | 30-second tick loop: per source load config, sync problems, decide due/quiet/housekeeping, run searches, schedule next run (interval +-30 %, 2–6 s pause between searches of one cycle) |
| `store.py` | SQLite schema and every read/write (listings, runs, source state, problems); WAL mode, short transactions, busy timeout; the WAL switch is retried up to `WAL_RETRIES` = 10 times on "database is locked" (0.5 s pause), other errors are not retried |
| `config.py` | paths, default configs, validation, last-valid cache (`ConfigCache`), atomic write |
| `clock.py` | pure time helpers: quiet hours, active minutes, night label, housekeeping due |
| `filters.py` | keyword filters (see "Listing filters") |
| `presence.py` | deciding what is gone: complete cycles and the nightly check with control probe |
| `watchdog.py` | `Watchdog`: heartbeat file plus daemon thread that ends the process when the heartbeat is stale; `read_heartbeat()` for the dashboard |
| `health.py` | problems lifecycle, `alert()` hook (log only), health report for `/api/health` |
| `migrate.py` | one-time import of the legacy JSON files |
| `sources/__init__.py` | `SOURCES` registry (name -> module) |
| `sources/base.py` | `FetchResult` (`listings`, `raw_count`, `http_status`, `page_ok`, `error`, `notice`; `outcome` is `ok`/`suspect`/`error`) |
| `matching.py` | `match_key()`: the key that groups the same flat across sources (see "Grouping via `match_key`") |
| `sources/kleinanzeigen.py`, `gewobag.py`, `howoge.py`, `inberlinwohnen.py`, `vonovia.py`, `deutschewohnen.py`, `adler.py`, `immoscout24.py` | one source each |
| `sources/vonovia_api.py` | shared base of `vonovia.py` and `deutschewohnen.py` (same group API): token, paging, entry -> listing; the two modules only pass a `Brand` |

### Store: tables and states

Database `data/wohnungsmonitor.db`.
- `listings` — `id` is `kleinanzeigen-<adid>`, `gewobag-<slug>`, `howoge-<uid>`, `inberlinwohnen-<id>`, `vonovia-<wrk_id>`, `deutschewohnen-<wrk_id>`, `adler-<data-object-id>` or `immoscout24-<expose id>`. `match_key` groups rows of the same flat (see below). `status` is `active` or `gone` (`gone_at`); `seen_at` NULL means "new" in the dashboard; `hidden_at` set means the user removed it (it never comes back, even if the source keeps delivering it); `missed_runs` counts consecutive complete cycles in which a "complete" source did not deliver it. Re-finding a listing only updates `last_seen_at` and changed fields, resets `missed_runs`, and turns `gone` back into `active` — `seen_at`/`hidden_at` are kept. Gone listings are deleted 30 days after `gone_at` (`Store.prune`), also hidden ones; that is the only deletion. There is no `max_listings_stored` any more.
- `runs` — one row per search fetch: `outcome` (`ok`/`suspect`/`error`), `http_status`, `raw_count` (before own filters), `kept_count`, `new_count`, `error`. Rows older than 14 days are pruned.
- `source_state` — per source `next_due_at` and `last_housekeeping_label` (the night label of the last nightly check), so schedules survive restarts.
- `problems` — open faults, one row per `(source, kind, subject)`; a source is unhealthy while it has any row. Kinds: `fetch` (subject = search name), `config` (config file invalid), `housekeeping` (nightly check unreliable).

### How a source plugs in

A module in `app/collector/sources/` exposing:
- `NAME` — source name, also the listing-ID prefix and the log prefix.
- `INVENTORY_MODE` — `"complete"` (one successful fetch shows the whole matching stock: gewobag incl. pagination, howoge) or `"partial"` (only the first result page: kleinanzeigen, immoscout24).
- `parse(text, search) -> (listings, raw_count, page_ok)` — pure, tested against fixtures in `tests/fixtures/`.
- `fetch(search) -> FetchResult` — never raises; wraps the HTTP call and `parse`.
- `check_alive(listing) -> "alive" | "gone" | "unknown"` — `partial` sources (kleinanzeigen, immoscout24) use it in the nightly check; the complete source gewobag uses it when a missing listing reaches the removal threshold (see Presence). Other complete sources define none.
- `PAGE_MARKER` idea: `page_ok` answers "does this response have the traits of a real result page?" so "source broken" is distinguishable from "genuinely nothing there". kleinanzeigen: `raw_count > 0`; gewobag: the rental search form (`PAGE_MARKER = "form.rental-form"`) is present, even with 0 hits; howoge: the response is JSON with the key `immoobjects`. Unreadable entries are counted and logged as WARNING; a response in which no entry is readable is not ok. Gewobag's pagination stops at `MAX_PAGES` = 10: a page that still has a next link after that is not ok ("mehr als 10 Seiten"), so nothing is marked gone.

`FetchResult.present_ids` (optional): ids the source knows to be present even though it did not deliver them as listings this run; when set, `presence.apply_complete_cycle` uses it instead of the listings' ids.

`FetchResult.notice` (optional, default `None`): inventory-comparison hint of a source. `None` = nothing to report, non-empty text = the comparison is disturbed, `""` = explicitly fine. The runner passes it to `health.set_inventory_problem()` only for `ok` results; failed results and `None` never open or close anything.

Then register it in `sources/__init__.py` and add its config filename/default to `config.py`. Runner, store and dashboard need no changes.

### inberlinwohnen.de (`sources/inberlinwohnen.py`)

Aggregator of the state-owned landlords (degewo, Gewobag, HOWOGE, WBM, ...), added as a safety net next to the direct sources. `INVENTORY_MODE = "complete"`. The page (`/wohnungsfinder/?page=N`) is server-rendered Livewire: each flat is a `wire:snapshot` attribute (HTML-escaped JSON) on its element, plus one snapshot carrying `itemIds` (the whole stock's ids, ~550) and `itemsPerPage`. `parse_page` reads these snapshots, not CSS. All filters (`bezirke`, `zimmer_von/bis`, `wbs`, `gesamtmiete_bis`, keywords) run client-side; the portal has no usable server-side filter. Numbers are read in German ("1.221,97", "2,5") and dot-decimal ("3.5"); unreadable or non-finite values count as unreadable and the flat is kept. A flat whose snapshot cannot be read at all is skipped with a WARNING and counted. Both `exclude_keywords` and `exclude_title_keywords` default to `[]` here (portal carries only offers; the shared title defaults dropped a real offer "Nachmieter gesucht – Familienwohnung ...").

Fetch pattern: a normal cycle fetches pages 1-2 only (newest flats). A **full run** (all pages, ~55, 1-2 s pause between requests) happens once per calendar day, after process start and after the search changed. After a failed or "suspect" full run the next full attempt comes after `FULL_RETRY_SECONDS` = 3600 s at the earliest. If the stock changes during the full run (a flat removed or added), page counts no longer match page 1's total and the run is reported `suspect` (nothing stored): safe, but shows as one failed run. A full run is bounded by `FULL_RUN_BUDGET_SECONDS` = 600 s (measured with `_monotonic`, checked before each further page); beyond it the run fails with "voller Lauf zu langsam" via the normal failed-full-run path (normal runs are not bounded). During a full run an INFO progress line `voller Lauf: Seite n/total` is logged every 10 pages. Requests use `timeout=(10, 30)` (connect, read); that limits each socket operation, not the whole request, hence the budget. A `deeplink` must start with http:// or https://, else the flat counts as unreadable. This state lives in memory in the module (`_state`), so a restart means a full run; it is not in the database.

`present_ids`: a normal cycle sees only two pages, but must not make older flats look gone, so it returns the filter-matching flats known from the last full run (plus newly matching ones) intersected with page 1's current `itemIds` list; before any full run it returns all listed ids. After a full run, flats listed in `itemIds` but never seen on any fetched page (page shifted while paging) count as matching until the next full run. A flat that no longer appears in `itemIds` drops out of `present_ids` at once.

`notice`: per search the in-memory state counts consecutive failed full runs (`full_failures`, last error in `full_error`; reset by a successful full run). From `FULL_FAILURES_BEFORE_NOTICE` = 3 on, every ok normal run returns a notice ("Voller Lauf n-mal in Folge gescheitert, zuletzt: ..."); a successful full run returns `""` (clears it); the failed runs themselves carry none.

### Landlord sources: Vonovia, Deutsche Wohnen, Adler

All three are `INVENTORY_MODE = "complete"` and each fetch returns Berlin's whole rental stock; there is no server-side area filter. `present_ids` is the stock before the collector's own filters (so a flat that merely stops matching the area filter is not treated as gone), and the filters run locally via `filters.area_match()`: `plz` (list of postcodes as text, numbers also accepted; a single string/number counts as a one-element list; missing/empty = all), `min_rooms`/`max_rooms` (missing = no bound; an unknown room count passes — better one too many than one missed). Keyword filters `exclude_keywords`/`exclude_title_keywords` default to none. Default configs use `DEFAULT_TARGET_PLZ` (32 postcodes around Prenzlauer Berg) and `min_rooms: 3`.

**Vonovia / Deutsche Wohnen (`sources/vonovia_api.py`, `vonovia.py`, `deutschewohnen.py`).** Both brands use the same group API with different `Brand` values (origin, list path, `data_set`, detail URL base). A fetch is: GET `/api/real-estate/search-token?dataSet=...` for an access token, then the list endpoint with header `x-von-search-token`, 50 entries per page (`limit`/`offset`), at most `MAX_PAGES` = 10 pages; the list's `paging.info.count` ends the loop. The `requests.Session` lives only inside one `fetch_brand()` call (token and list calls must share cookies), never across fetches. IDs are `<name>-<wrk_id>`; entries without `wrk_id`/`slug` count as unreadable and entries that are not rentals (`vermarktungsart_miete != "1"`) are skipped. A token response without a token fails with step "Zugangsschlüssel" and no list call is made; HTTP errors fail with the step name and status; a rental entry's `wrk_id` counts as present as soon as it is known, even if the rest cannot be converted (it is then counted unreadable); `vermarktungsart_miete` is accepted as `"1"` or `1`. Completeness check: the entries received over all pages must reach `paging.info.count`; a missing/unreadable `count` on any page, or paging that stops (short/empty page, e.g. a server-capped page size) below `count`, gives outcome "suspect" + WARNING (`count` 0 with no entries is ok). A non-empty page without any readable rental (query is `rentType=miete`, so this means a format change) -> `page_ok` False + WARNING; more than 10 pages -> failed (stock incomplete, nothing is marked gone).

*Trap: 406.* The list endpoint answers HTTP 406 unless the full fixed parameter set (`COMMON_PARAMS` plus the brand's `extra_params`) is sent, even though those parameters filter nothing useful. Do not trim them.

*Token use is approved, keep the interval modest.* Fetching a search token from the sites' token endpoint is a deliberate step the user explicitly approved on 2026-12-14. In return the poll interval must stay at roughly 15 minutes or more (default 1050 s, ±30 % jitter). `validate_config` rejects `check_interval_seconds` below 900 for `vonovia` and `deutschewohnen` (dashboard save and file load alike; a bad file falls back to the last valid config), and `settings(cfg, source)` uses the source's `DEFAULT_CONFIGS` interval when the key is missing.

**Adler (`sources/adler.py`).** One GET of the server-rendered search page (all Berlin rentals in one response, `div.single-object` cards with `data-object-id`; ID `adler-<data-object-id>`). A card's `adler-<id>` counts as present as soon as its `data-object-id` is known, even if the rest of the card is unreadable. `page_ok` requires the counter `span.object-found-count`, at least one readable card if there are cards, and counter <= number of present ids (otherwise the stock would be incomplete). Counter 0 with no cards is a valid empty result; a page without counter, or with cards but none readable, is not ok, so the stock is never wiped on a format change. Default interval 600 s. Request timeout `TIMEOUT_SECONDS = 45`: the page sometimes takes over 20 s to answer (both first fetches from the server on 2026-12-14 timed out at 20 s, while manual tests took 2.5–4 s; one 503 after 10 s).

### ImmoScout24 (`sources/immoscout24.py`)

`INVENTORY_MODE = "partial"`, ID `immoscout24-<id>`. Uses the mobile app's API (`api.mobile.immobilienscout24.de`), not the website, so there is no browser protection layer. It is an unofficial interface: the app identifiers are hard-coded (`SEARCH_USER_AGENT` for the list call, `EXPOSE_USER_AGENT` for the detail call) and may need updating. Reference for endpoints, parameters and app identifiers: Fredy (`lib/services/immoscout/mobileApi.js`); look there first when something changes.

- **Search:** exactly one `POST {API}/search/list` per search, JSON body `{"supportedResultListType": [], "userData": {}}`, `pagesize=100`, sorted by `-firstactivation`, only the first page. Region `/de/berlin/berlin`, `realestatetype=apartmentrent`, `pricetype=calculatedtotalrent`; `numberofrooms` is sent when `min_rooms`/`max_rooms` is set (`"3.0-"`, `"3.0-4.0"`). Entries with `type == "EXPOSE_RESULT"` are read: `id`, `address.line`, `title`, and `attributes` (price and area found by their unit `€` / `m²`, rooms by `Zi.`). Address and room count are only text here, so PLZ and rooms are checked locally with `filters.area_match()`.
- **Rejected app identifier:** when the API rejects the identifier it answers HTTP 200 *without JSON*. `parse()` then logs a WARNING ("App-Kennung abgelehnt?") and the run is not `ok`. The fix is to update `SEARCH_USER_AGENT` / `EXPOSE_USER_AGENT` from Fredy, not to change the parser. HTTP 200 with JSON but no `resultListItems` is a format change, also not ok. An empty `resultListItems` is never ok (the query covers all of Berlin, ~2000 hits, so empty means soft block or defect); entries present but none readable is not ok; readable entries but none with a postcode in `address.line` is not ok (format change).
- **Keyword defaults:** `DEFAULT_EXCLUDE_KEYWORDS_IS24` is the shared Kleinanzeigen list *without* `nachmiete`. "Nachmieter gesucht" is usually a normal open-ended contract on ImmoScout24, so it stays in (user decision, 2026-12-14). Used only when the search has no `exclude_keywords` key; `exclude_title_keywords` defaults to `[]`.
- **Why partial:** only the first 100 entries (newest first) are fetched, so a missing listing does not mean it is gone. Presence therefore runs through the nightly check only.
- **Nightly check:** `check_alive(listing)` makes exactly one `GET {API}/expose/<id>` with `EXPOSE_USER_AGENT`. HTTP 200 with a JSON object → `alive`; **only HTTP 404 → `gone`**; 429, 5xx, a 200 without JSON object, network errors and any other status → `unknown` (never `gone`). It never raises.
- **Interval:** default `check_interval_seconds` 600; `validate_config` rejects values below `MIN_INTERVAL_BY_SOURCE["immoscout24"]` = 430 (430 × 0.7 jitter ≥ 300 s shortest gap; the file falls back to the last valid config). The interval is kept modest because the interface is unofficial.
- **Config:** `immoscout24_config.json`, default search "ImmoScout24 – Prenzlauer Berg und Umgebung" (`plz` = `DEFAULT_TARGET_PLZ`, `min_rooms` 3), `housekeeping_hour` 2. No `exclude_keywords` key in the default, so the module default applies.

### Grouping via `match_key`

The same flat can arrive from a direct source (gewobag, howoge) and from inberlinwohnen, as separate rows. `matching.match_key(listing_id, url)` (stored in column `listings.match_key`, backfilled on start) is `"<domain>/<last path segment without .html, lowercase>"` for URLs on `gewobag.de` and `howoge.de` only; otherwise it is the listing id itself. Why only those two: the segment is the landlord's own object id there, identical in the direct source and in inberlinwohnen's deeplink. Other landlords' links are not safe to match (GESOBAU links have no path segment at all, WBM/degewo use other id schemes), and a wrong merge would hide a real flat, so they stay separate.

Rules (in `Store`): `visible_listings()` shows one entry per `match_key`; the group is visible if at least one row is `active` and no row is hidden; the shown row is preferably one whose source is not `inberlinwohnen`; `found_at` is the oldest `first_seen_at` of the group; `is_new` only if no row of the group has `seen_at`. `Store.hide()` hides the whole group. Any later evaluation over listings (push notifications, statistics, ...) must go through `match_key`, otherwise one flat is reported twice.

A newly inserted row inherits the latest non-null `hidden_at` and `seen_at` of the rows already in its `match_key` group (insert path of `upsert_listings` only; existing rows are never touched). Otherwise the 30-day prune of a hidden row would make the flat reappear when another source delivers it later.

### Presence: when is a listing "gone"

Nothing is marked gone in a run that is not `ok`; when in doubt, keep data. Gone is reversible (re-finding makes it active again). Writes to a listing's `missed_runs`/`status` are guarded: they happen only if the row is still active, `missed_runs` and `last_seen_at` are unchanged since it was read (so a listing seen during a check window is never removed).
- **complete sources:** a cycle is complete if *all* configured searches of the source were `ok`. An active listing of the source missing from the union of two consecutive complete cycles reaches the threshold (`MISSED_RUNS_UNTIL_GONE = 2`). Only gewobag has `check_alive`, so only there the listing is first checked on its own page (`apply_complete_cycle(check_alive=…)`): `gone` (404) removes it; `alive` and `unknown` keep it, `missed_runs` is reset to 0 (INFO "Einzelseite noch erreichbar"). At most `MAX_PAGE_CHECKS_PER_CYCLE` = 5 such page checks run per cycle, `PAUSE_SECONDS` = 3 s apart; listings beyond the cap stay at the threshold untouched and are checked in a later cycle. Consequence: a complete source with an *empty* search list does not wipe its listings — for gewobag only listings whose own page answers 404 go (the others stay, at most 5 page checks per cycle).
- **partial sources (kleinanzeigen, immoscout24):** once per night (inside Nachtruhe, at/after `housekeeping_hour`, once per night even if the attempt was unreliable; `MAX_UNKNOWN_IN_A_ROW` = 5 consecutive `unknown` results abort the run as unreliable) `presence.run_housekeeping()` checks every active listing via `check_alive()` (3 s pause between requests; `unknown` stays active). **Control probe:** first up to 3 listings with `last_seen_at` within the last 180 *active* minutes (`CONTROL_COUNT`, `CONTROL_MAX_ACTIVE_MINUTES`) are checked; if there are none or any does not look `alive`, the run is aborted, nothing is marked and a `housekeeping` problem is opened. **Repeat at the end:** if anything would be marked gone, the newest control listing is checked once more before `mark_gone`; if it no longer looks alive (a block that began mid-run), nothing is marked gone and the `housekeeping` problem is opened. **Brake (per-night cap):** limit = max(`MIN_GONE_FOR_BRAKE` = 3, floor(`MAX_GONE_SHARE` = 30 % × active listings of the source, controls included)). If more listings than that would be gone, only `limit` of them (oldest `last_seen_at` first) are marked; the rest stays active and is checked again next night. The night still counts as reliable, but the `housekeeping` problem is opened with reason "Bremse: <limit> von <n> markiert, Rest folgt in der nächsten Nacht". The cap applies after the end re-check. The problem ends with the next uncapped, reliable night run.

### Health rules

- `fetch` problem (per search): opens when the last `ok` run of that search is more than **30 active minutes** ago (Nachtruhe does not count; `FETCH_MAX_ACTIVE_MINUTES`) *and* at least **3** runs were attempted since (`FETCH_MIN_ATTEMPTS`); a single 500 therefore triggers nothing. Closes on the next `ok` run of that search or when the search disappears from the config.
- Staleness (computed in `health.report()` on each `/api/health` call, never stored, detail "Seit n Minuten kein Abruf", `since` null): the active minutes since the search's last run (any outcome) above `max(3 × interval in minutes, 30)` make the source unhealthy. A search that never ran counts from the collector heartbeat instead, and is flagged only if that heartbeat is older than the threshold; without heartbeat information it is not flagged. Needs `now` and per-source settings (the dashboard passes both).
- A source whose config has no search at all gets a computed `config` problem "Keine Suche konfiguriert" (not stored).
- `config` problem: opens when a config file is invalid (JSON, `searches` list, every search has a unique `name`, `check_interval_seconds` a finite number between 60 and 86400 (one day) and at least the source's minimum where one exists, `quiet_hours`, `housekeeping_hour` inside the quiet hours (otherwise the nightly check would never run)); the collector keeps working with the last valid version. Closes when the file reads valid again.
- `housekeeping` problem: see control probe above. It is also reused as the "Bestandsabgleich" problem (detail `Bestandsabgleich: ...`) with subject = search name, set from `FetchResult.notice` via `health.set_inventory_problem()` (inberlinwohnen: 3+ failed full runs in a row). Reason for reuse: the table allows exactly three kinds, and both mean "the gone-comparison is not reliable right now"; the nightly-check problem has subject `""`, so the two never collide. It closes on an ok result with `notice == ""`, or when `sync_searches` sees the search gone from the config (`sync_searches` closes `fetch` and `housekeeping` problems with a non-empty subject for removed searches, never the one with subject `""`).
- Each problem closes only through its own success event — an `ok` fetch does not clear a config or housekeeping problem. `alert(text)` is an attach point that only logs (alert channel deliberately deferred); a problem is re-alerted every 24 h while open.
- `GET /api/health` returns per source `healthy`, the open `problems` (`kind`, `subject`, `since`, `detail`) and per search `last_run_at`, `last_outcome`, `last_ok_at`, `last_raw_count`, `last_error`; plus a `collector` block (`heartbeat_at`, `age_seconds`, `alive`; `alive` = heartbeat younger than 1800 s) read from `collector.heartbeat`.

### Watchdog

`Watchdog` (`watchdog.py`) runs as a daemon thread inside the collector process. Why in-process: the collector sends the alerts itself, so a hang would otherwise be silent. The runner knows only a `heartbeat_fn`; it beats at the start of each tick, after each search, and in every pause of the nightly check. If no beat comes for `MAX_AGE_SECONDS` = 1800 s (a full portal run may take 600 s), the thread logs `[ALARM] ... Herzschlag ...`, calls `logging.shutdown()` and `os._exit(1)`; the entrypoint then stops the container and Docker restarts it. The check runs every 30 s. A heartbeat file that cannot be written is logged once per failure streak; the in-memory timestamp still protects against hangs. Before logging, the watchdog arms a daemon `threading.Timer` (`EXIT_GRACE_SECONDS` = 10 s) that calls `os._exit(1)` on its own: the exit must not depend on logging locks, which the hung main thread may hold (blocked pipe, stalled log write). Limits: a hang that holds the GIL (e.g. catastrophic regex backtracking) is not caught by the in-process watchdog; a hang that repeats on every start leads to a restart roughly every 30 min that is visible only in the log (`[ALARM]` lines), not in `/api/health`.

### Scheduling and Nachtruhe

The runner ticks every 30 s; due times live in `source_state`, so restarts do not lose them. A source is due when `next_due_at` is reached (or is missing, or lies more than 2 intervals in the future) and it is not in quiet hours. Quiet hours default to 22:00–06:00 per source (`quiet_hours` in the config). The nightly check is due when the hour is at or after `housekeeping_hour` measured inside the quiet window and the current night has not had it yet — a restart at 03:00 catches it up. `check_interval_seconds` and `housekeeping_hour` are read from each source's own config file (defaults: kleinanzeigen 300 / 2, howoge 300, gewobag 300; the default configs of vonovia and deutschewohnen use 1050, adler 600).

### Dashboard: one `Store` per request

`dashboard.py` opens a `Store` (SQLite connection) per request in `flask.g` and closes it in the app-context teardown. **Do not reintroduce a single shared connection** — Flask's threaded server then raises `sqlite3.ProgrammingError` (objects created in a different thread).

### Data files (`/data`, not in git)

- `wohnungsmonitor.db` (+ `-wal`/`-shm`) — the SQLite database described above.
- `config.json` — kleinanzeigen searches + `check_interval_seconds`, `housekeeping_hour`, optional `quiet_hours`; auto-created from `DEFAULT_CONFIGS` in `config.py` if missing. `max_listings_stored` and `user_agent` are ignored. A legacy search with `"source": "gewobag"` in this file is skipped with a warning (Gewobag uses its own file).
- `gewobag_config.json` — Gewobag searches (`bezirke`, `zimmer_von`/`bis`, ...); auto-created if missing.
- `howoge_config.json` — HOWOGE searches + `check_interval_seconds`; auto-created if missing.
- `inberlinwohnen_config.json` — inberlinwohnen searches + `check_interval_seconds`; auto-created if missing.
- `vonovia_config.json`, `deutschewohnen_config.json`, `adler_config.json` — landlord searches (`plz`, `min_rooms`, `max_rooms`, ...) + `check_interval_seconds` (1050 / 1050 / 600); auto-created if missing.
- `immoscout24_config.json` — ImmoScout24 searches (`plz`, `min_rooms`, `max_rooms`, optional `exclude_keywords`/`exclude_title_keywords`) + `check_interval_seconds` (600, minimum 430) + `housekeeping_hour`; auto-created if missing.
- `collector.heartbeat` — ISO timestamp of the collector's last heartbeat (display only; the watchdog uses in-memory time).
- `crawler.log` — shared rotating log (5 MB x 3) with the source in the prefix; tailed by `docker compose logs` and `/api/log`. `howoge_crawler.log` is no longer written.
- `listings.json.migrated`, `howoge_listings.json.migrated` — leftovers of the one-time import: on first start with an empty database `migrate_legacy()` imports `listings.json`/`howoge_listings.json` (kleinanzeigen IDs get the `kleinanzeigen-` prefix; `is_new: false` becomes `seen_at = first_seen_at`) and renames the files. Unreadable files stay in place with an error in the log. `housekeeping_state.json` is obsolete.

Config files are re-read at every due check, so edits apply on the next cycle without a restart; `data/*.json` writes are atomic (temp file + rename).

### Request pattern: no shared `requests.Session`

kleinanzeigen.de runs Akamai bot protection: a *reused* `requests.Session` gets correct results on its first request only — every subsequent request on that same session comes back HTTP 200 but with zero listings (silently, no error), because the `_abck` cookie set on the first response marks the session as a bot without real browser JS execution. Verified by direct reproduction (3/3 fresh sessions succeeded; every session-reuse attempt failed on the 2nd request). Because of this, `fetch()` and `check_alive()` in `sources/kleinanzeigen.py` deliberately use `requests.get()` fresh per call rather than a session passed down from the `Runner`. **Do not reintroduce a shared session for kleinanzeigen.de calls** — it will silently zero out results after the first cycle following every container restart, which is hard to notice since requests still return 200.

### kleinanzeigen parsing: structure, not class names

kleinanzeigen.de redesigned its result page around 2026-09-01: cards are now `<article data-adid=… data-href=…>` styled with Tailwind utility classes only — the old `aditem-*` classes are gone. `_parse_cards()` (called by `parse()` in `sources/kleinanzeigen.py`) therefore reads by structure (heading `h3`, the `p` right after it as description, the `p` that consists *only* of a price, the `span` starting with a 5-digit PLZ and its parent for location + distance); the old selectors remain only as fallback. Highlighted ("TOP") ads appear twice in one result page, so `_parse_cards()` dedups by ID (`seen_ids`) — otherwise `raw_count`/`kept_count` of the run would count the same ad twice. As a second line of defence `Store.upsert_listings()` skips a repeated ID within one batch (first copy wins), so the duplicate can never count as new or as an update.

Two silent-failure lessons from that outage (zero kleinanzeigen results from 2026-09-01 to 2026-12-14, unnoticed): don't send your own `Accept-Encoding` with `br` (requests can't decode Brotli without an extra package, the parser got binary garbage), and a 200 response with zero parsed cards makes `parse()` return `page_ok = False`, so `fetch()` logs a WARNING and the run's outcome is `suspect` (HTTP 200 without a recognisable result page; nothing is stored or marked gone for that run), not a quiet `ok` — in Berlin it's practically always a defect, not "nothing new".

### Listing filters happen in two stages

kleinanzeigen's own search filters (room count `zimmer_d`, `swap_s`) don't distinguish "whole apartment" from "WG-Zimmer" (single room in a shared flat) or "Zwischenmiete"/"Untermiete" (temporary sublet) — both are filed under the same "Wohnung mieten" category with the whole apartment's room count attached. So filtering happens in `parse()` (`sources/kleinanzeigen.py`) after `_parse_cards()`, in order — the two keyword stages via `apply_keyword_filter()` in `filters.py`:
1. `exclude_title_keywords` (default: `gesuch`, `gesucht`, `suche `, `suchen `, `sucht `) — matched against the **title only**, via `matched_exclude_keyword()`. Catches *Gesuche* (someone looking for a flat), which kleinanzeigen mixes into Angebote results non-deterministically: verified in the then-`crawler.log` that the exact same URL returned Gesuche on 2026-08-25 but only Angebote when re-fetched later, and that adding `anzeige:angebote` to the URL changed nothing (identical ID sets). So this is filtered client-side, not via the URL. Title-only on purpose — "Sie suchen …" is common marketing text in normal listings' descriptions and would cause mass false positives.
2. `exclude_keywords` (default: `wg-zimmer`, `wg zimmer`, `in wg`, `private room`, `privatzimmer`, `zwischenmiete`, `untermiete`, `befristet`, `befristung`, `nachmiete`, `auf zeit`, `zeitmiete`, `zwischenmieter`, `temporär`, `temporaer`, `temporary`, `sublease`, `sublet`, ` months`, `eine woche`, ` a week`, `möbliert`, `moebliert`, `furnished`) — matched against `title + description`. A match directly preceded by the negation prefix `un` is ignored (`befristet` does not hit `unbefristet`, `möbliert` not `unmöbliert`), but compounds still hit (`vollmöbliert`, `Wohnungsuntermiete`); space-prefixed/suffixed keywords stay plain substring matches; `in wg` does not hit when followed by `-geeign`/` geeign` ("WG-geeignet"). Step 1 (title keywords) stays a plain substring match, so `Wohnungsgesuch` still matches `gesuch`. `apply_keyword_filter()` logs one INFO summary per run with the count per keyword; per-listing lines are DEBUG. Configurable per-search, falls back to `DEFAULT_EXCLUDE_KEYWORDS` (in `filters.py`) if the config doesn't set it.

Both lists are compared after `_normalize()` (lowercase + `ä→ae`/`ö→oe`/`ü→ue`/`ß→ss`), so keyword and listing text match regardless of umlaut spelling. Two deliberate choices, both validated against the 102 real stored listings: `nachmiete` (not `nachmieter`) so `(Nachmiete)` is caught too — all 7 listings that matched only via description were genuine Nachmieter handovers, zero false positives; and `möbliert`/`furnished` excluded wholesale (user's call, 2026-08-26) because on kleinanzeigen furnished is almost always short-term — the accepted cost is that a genuinely unlimited furnished flat gets dropped with it. ` monate` was deliberately **left out**: it would false-positive on "3 Monate Kaution" in normal listings.
3. `max_distance_km` — post-filter using a regex extracted from the location string (kleinanzeigen's own radius filter is coarser than this).

If tightening these filters further, test against real stored data first (dump `title`+`description` from the `listings` table of `data/wohnungsmonitor.db`, or from `data/listings.json.migrated` for the pre-migration entries, and check which entries would be newly excluded) — keyword filters are prone to false positives like "4-Zimmer-Wohnung ... WG geeignet" (a normal whole-apartment listing that merely mentions it'd suit a shared household) being wrongly caught by a bare `"wg"` match.

## Config fields (per search)

See README.md's field table for the full list. Kleinanzeigen: besides its native URL params, `max_distance_km` and `exclude_keywords` are client-side post-filters, not passed to the URL.

Gewobag searches use a district-based field set: `bezirke` (list of Gewobag district slugs, taken straight from their site's own filter URL, e.g. `pankow`, `pankow-prenzlauer-berg`, `friedrichshain-kreuzberg-friedrichshain`), `zimmer_von`/`zimmer_bis`, `gesamtmiete_von`/`gesamtmiete_bis`, `gesamtflaeche_von`/`gesamtflaeche_bis`, `objekttyp` (default `["wohnung"]`). `max_distance_km` doesn't apply (no radius concept); `exclude_keywords` still works if set, but defaults to `[]` since Gewobag's own "Wohnung" category is curated.

HOWOGE searches: `kiez` (list of Berlin Bezirk names, passed to HOWOGE's API server-side), `wbs` (`"ja"`/`"nein"`, filtered locally on each object's own `wbs` field — the server ignores the parameter, verified 2026-12-14: with `nein`, `ja` and without it the endpoint returned the same 52 objects), `min_rooms`/`max_rooms` (client-side post-filter — HOWOGE's API only accepts a single exact room count). HOWOGE's search always returns its entire current stock, so one filtered fetch per search is already the complete inventory.

inberlinwohnen searches: `bezirke` (whole Bezirk names, case-insensitive; empty = all), `zimmer_von`/`zimmer_bis`, `wbs` (`"ja"`/`"nein"`), `gesamtmiete_bis`, optional `exclude_keywords`/`exclude_title_keywords` (default `[]`). All filters are client-side. One search is expected: the portal's whole stock is fetched per search, so more searches re-fetch the pages.

ImmoScout24 searches: see the section "ImmoScout24 (`sources/immoscout24.py`)" above.

Vonovia / Deutsche Wohnen / Adler searches: `plz` (list of postcodes, empty/missing = all of Berlin), `min_rooms`/`max_rooms`, optional `exclude_keywords`/`exclude_title_keywords` (default `[]`). All client-side, see "Landlord sources".

The dashboard's config screen (mobile and desktop) is generated from `config.SOURCE_LABELS` (display order = dict order; passed to the template as `source_labels` and as the JS constant `SOURCE_LABELS`), one textarea per file (`/api/config?source=...`); a new source needs an entry there; saves are validated server-side (HTTP 400 with a German message on error). The save button shows three distinct messages: "Ungültiges JSON: …" (not sent), "Speichern fehlgeschlagen: …" (request did not reach the server), "Nicht gespeichert: …" (server rejected it). `validate_config(cfg, source)` and `settings(cfg, source)` take the source name as a required argument (no default), so each config is checked against its own source's rules.

## Commands

```bash
python3 -m pytest -q                       # full suite, from the repo root (pytest.ini sets pythonpath = app)
python3 -m py_compile app/dashboard.py app/collector/*.py app/collector/sources/*.py

# Local dev run (DATA_DIR defaults to /data, which likely isn't writable locally)
cd app && DATA_DIR=../data python3 -m collector
DATA_DIR=./data python3 app/dashboard.py

# Docker (see README.md for the full command list)
docker compose up -d --build
docker compose logs -f
docker compose restart
```

## Deployment

This repo is developed locally but **runs on a separate home server**, not this machine. The server is reachable via the SSH alias `homeserver` and has its own git clone at `/opt/wohnungsmonitor-docker` (same GitHub remote as local: `github.com/Aniflu/Wohnungssuche`), running via `docker compose` as the `wohnungsmonitor` container. To ship a change:

```bash
git push origin main   # from this local repo
ssh homeserver 'cd /opt/wohnungsmonitor-docker && git pull && docker compose up -d --build'
```

There's also an inactive/legacy `wohnungsmonitor-crawler`/`wohnungsmonitor-dashboard` systemd setup at `/home/robs/wohnungsmonitor` on the server — not the live deployment, ignore it unless told otherwise.

Because of the Nachtruhe window (22:00–06:00 by default), a container restart during quiet hours does **not** trigger an immediate fetch — the collector just waits for the end of the quiet window (the nightly check of kleinanzeigen is caught up if due). This applies to all three sources, which share the one collector process. To force a one-off fetch outside the normal schedule, run a cycle directly inside the running container instead of restarting (`run_cycle` writes to the database; `fetch()` alone only returns a result):

```bash
docker exec wohnungsmonitor sh -c 'cd /app/app && python3 -c "
from collector.config import DATA_DIR, DB_FILE, ConfigCache, settings
from collector.runner import Runner
from collector.sources import SOURCES
from collector.store import Store
cache = ConfigCache(DATA_DIR)
cfg, _ = cache.load(\"howoge\")
Runner(Store(DB_FILE), SOURCES, cache).run_cycle(\"howoge\", settings(cfg))
"'
```

After a deploy, check `curl -s localhost:5000/api/health` — each source should be `healthy: true` after its first cycle.
