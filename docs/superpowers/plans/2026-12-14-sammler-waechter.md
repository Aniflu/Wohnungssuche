# Wächter, Bestandsabgleich-Störung, vererbter Zustand – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A hung collector restarts itself, permanently failing full runs of inberlinwohnen become a visible problem, and "hidden"/"seen" survive the deletion of single rows of a flat.

**Architecture:** A watchdog thread inside the collector process ends the process when the main thread stops beating (the entrypoint then stops the container, Docker restarts it). `FetchResult` gets a `notice` field which the runner turns into a `housekeeping` problem per search. `Store.upsert_listings` copies `hidden_at`/`seen_at` from rows with the same `match_key` when inserting.

**Tech Stack:** Python 3.12, SQLite, Flask, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-14-sammler-waechter-design.md`

## Global Constraints

- Tests: `python3 -m pytest -q` from the repo root (currently 242 passed) and `python3 -m py_compile app/dashboard.py app/collector/*.py app/collector/sources/*.py`. No network, no real sleeping, no real threads waiting in tests: time and sleeping are injected.
- No new dependencies. No changes to the `problems` table schema (kinds stay `fetch`, `config`, `housekeeping`).
- Code comments, log messages, README: German, in the style of the surrounding code. CLAUDE.md: English. Commit messages: English, ending with the line `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.
- Exact values: heartbeat limit `1800` s; watchdog check every `30` s; heartbeat file `collector.heartbeat` in `DATA_DIR`; notice from the `3`rd consecutive failed full run.
- Existing sources (kleinanzeigen, gewobag, howoge) must behave exactly as before; `notice` defaults to `None`.
- Never raise out of `Watchdog.beat()`, `fetch()` or the runner's tick.

## Review Focus

1. Heartbeat file not writable (disk full, read-only volume): the collector keeps collecting, logs it, the in-memory heartbeat still protects against hangs. → Task 1 test.
2. A legitimately long step (full portal run up to 600 s, nightly check with many listings): must never trigger the watchdog. → Task 1 tests (beat after each search and in each nightly pause).
3. A search is renamed or deleted while its "Bestandsabgleich" problem is open: the problem closes; the nightly-check problem of kleinanzeigen (subject `""`) must not be closed by that. → Task 2 test.
4. A failed fetch carrying a notice, or an `ok` fetch of a source without notice: no problem is opened or closed. → Task 2 test.
5. A new row whose group contains several rows with different `hidden_at`/`seen_at`, or rows without either: takes the latest non-null value each, existing rows untouched. → Task 3 test.

---

### Task 1: Watchdog and heartbeat

**Files:**
- Create: `app/collector/watchdog.py`, `tests/test_watchdog.py`
- Modify: `app/collector/config.py` (add `HEARTBEAT_FILE = DATA_DIR / "collector.heartbeat"` next to `LOG_FILE`), `app/collector/runner.py`, `app/collector/__main__.py`, `app/dashboard.py` (`/api/health`), `tests/test_runner.py`, `tests/test_dashboard.py`, `README.md`, `CLAUDE.md`

**Interfaces:**
- Produces:
  - `watchdog.MAX_AGE_SECONDS = 1800`, `watchdog.CHECK_SECONDS = 30`
  - `class Watchdog(heartbeat_file: Path, max_age_seconds: float = MAX_AGE_SECONDS, *, monotonic_fn=time.monotonic, now_fn=datetime.now, exit_fn=os._exit)` with `beat() -> None`, `age_seconds() -> float`, `expired() -> bool`, `check() -> bool`, `start() -> None`
  - `watchdog.read_heartbeat(heartbeat_file: Path, now: datetime) -> dict` returning `{"heartbeat_at": str | None, "age_seconds": int | None, "alive": bool}`
  - `Runner(..., heartbeat_fn=lambda: None)` keyword argument

- [ ] **Step 1: Write failing tests in `tests/test_watchdog.py`** (fake monotonic clock as a mutable list/dict, `exit_fn` records its argument, `tmp_path` for the file):
  - `test_beat_writes_iso_timestamp_to_file`: after `beat()` the file contains `now_fn().isoformat()`.
  - `test_not_expired_at_exactly_the_limit_and_expired_after`: beat at t=0; at t=1800 `expired()` is False, at t=1800.1 True.
  - `test_beat_resets_the_age`: beat at 0, beat at 1700, at 3400 not expired.
  - `test_check_exits_with_code_1_and_logs_alarm_when_expired`: `check()` returns True, `exit_fn` called once with `1`, caplog has a WARNING/ERROR record containing `[ALARM]` and `Herzschlag`; when not expired `check()` returns False and `exit_fn` is not called.
  - `test_beat_never_raises_when_file_is_not_writable`: `heartbeat_file` is a path inside a non-existing directory; `beat()` does not raise, logs once at WARNING, and the in-memory age is still reset (not expired afterwards).
  - `test_start_beats_first_and_runs_a_daemon_thread`: monkeypatch `threading.Thread` in the module with a recorder; `start()` writes the file, creates the thread with `daemon=True` and starts it. (No real thread, no waiting.)
  - `test_read_heartbeat`: missing file → `{"heartbeat_at": None, "age_seconds": None, "alive": False}`; file with a timestamp 60 s before `now` → `age_seconds == 60`, `alive` True; 1801 s before → `alive` False; unreadable content (`"kaputt"`) → same as missing.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_watchdog.py -q` → fails (module missing).
- [ ] **Step 3: Implement `app/collector/watchdog.py`.** `beat()` stores `monotonic_fn()` and writes the file (plain `write_text`, wrapped in `try/except OSError` → `log.warning`, only once per failure streak). `check()` = if `expired()`: log `[ALARM] Sammler ohne Herzschlag seit N Minuten – Prozess wird beendet, der Container startet neu`, `logging.shutdown()`, `exit_fn(1)`, return True. `start()` = `beat()`, then a daemon thread looping `time.sleep(CHECK_SECONDS)` + `check()`; the loop body is wrapped so that an exception in `check()` is logged and the loop continues. `read_heartbeat` is a module function (used by the dashboard, which has no `Watchdog`).
- [ ] **Step 4: Write failing tests in `tests/test_runner.py`** (use the existing `FakeClock`, `StubConfig`, `cfg`, `ok`, `fake_source` helpers; `beats = []`, `heartbeat_fn=lambda: beats.append(1)`):
  - `test_heartbeat_at_tick_start_and_after_each_search`: one source, two searches, due → after `tick()` `len(beats) == 3`.
  - `test_heartbeat_even_when_nothing_is_due`: source not due → `len(beats) == 1`.
  - `test_heartbeat_during_nightly_check_pauses`: partial source at `NIGHT_0300` with ≥ 3 active listings recently seen (see the existing housekeeping tests in this file for the setup) → beats > 1, i.e. at least one beat per pause of the nightly check.
  - `test_failing_heartbeat_fn_does_not_stop_the_tick`: `heartbeat_fn` raises `RuntimeError` → `tick()` does not raise and the search is still fetched.
- [ ] **Step 5: Implement in `runner.py`.** `Runner.__init__` takes `heartbeat_fn=lambda: None`; private `_beat()` calls it inside `try/except Exception` (log.exception). Call `_beat()` first thing in `tick()`, after each `_run_search` in `run_cycle`, and pass a wrapper to `presence.run_housekeeping(..., sleep_fn=...)` that calls `_beat()` then `self.sleep_fn(seconds)`.
- [ ] **Step 6: Wire in `__main__.py`:** `wd = Watchdog(HEARTBEAT_FILE)`; `wd.start()` after logging setup and before `Store(...)`; `Runner(..., heartbeat_fn=wd.beat)`.
- [ ] **Step 7: `/api/health`:** the response keeps one key per source and gains the key `"collector"` with `read_heartbeat(heartbeat_file, datetime.now())`. Follow how `dashboard.py` already derives `log_file` for the path. Tests in `tests/test_dashboard.py`: `test_health_reports_collector_heartbeat` (file written with a fresh timestamp → `alive` True, `age_seconds` small int) and `test_health_without_heartbeat_file` (→ `alive` False, both other fields None; the per-source entries are still there). Adapt existing health tests only where they assert the exact key set.
- [ ] **Step 8: Docs.** README: short German section "Wächter" (what it does, 30 minutes, the `[ALARM]` line, the `collector` block in `/api/health`). CLAUDE.md: module-map row for `watchdog.py`, `collector.heartbeat` under "Data files", a short "Watchdog" subsection (why a thread inside the collector: the collector sends the alerts itself, so a hang would be silent; 1800 s because a full portal run may take 600 s; the runner only knows `heartbeat_fn`), `/api/health` description.
- [ ] **Step 9: Run** the full suite and `py_compile` → all pass. **Commit** `Add collector watchdog with heartbeat`.

---

### Task 2: Problem "Bestandsabgleich" for failing full runs

**Files:**
- Modify: `app/collector/sources/base.py`, `app/collector/sources/inberlinwohnen.py`, `app/collector/health.py`, `app/collector/runner.py`, `tests/test_source_inberlinwohnen_fetch.py`, `tests/test_health.py`, `tests/test_runner.py`, `README.md`, `CLAUDE.md`

**Interfaces:**
- Produces:
  - `FetchResult.notice: str | None = None` (after `present_ids`). `None` = nothing to report, non-empty text = inventory comparison disturbed, `""` = explicitly fine.
  - `health.set_inventory_problem(store, source: str, search_name: str, notice: str | None, now: datetime) -> None`
  - `inberlinwohnen.FULL_FAILURES_BEFORE_NOTICE = 3`; state per search gains `"full_failures": 0` and `"full_error": None`.

- [ ] **Step 1: Failing tests in `tests/test_source_inberlinwohnen_fetch.py`** (existing `env` fixture; a full run is made to fail the way `test_failed_full_run_backs_off_for_an_hour` does; advance `env["now"]` by 1 h between attempts):
  - `test_successful_full_run_reports_inventory_fine`: first fetch → `notice == ""`.
  - `test_normal_run_without_failures_has_no_notice`: second fetch (normal run) → `notice is None`.
  - `test_notice_from_the_third_failed_full_run_on`: failed full runs 1 and 2, each followed by a normal run that is ok with `notice is None`; after failed full run 3 the next ok normal run has a `notice` containing `3-mal` and the last error text; the failed results themselves have `notice is None`.
  - `test_successful_full_run_clears_the_notice`: after the above, the portal works again, 1 h later → full run ok, `notice == ""`; following normal run `notice is None`.
  - `test_exception_in_full_run_counts_as_failure`: three full runs failing by `OSError` → next ok run carries the notice with `OSError` in it.
- [ ] **Step 2: Implement in `inberlinwohnen.py`.** In `fetch()`: on a failed full run increment `st["full_failures"]`, store `st["full_error"] = result.error or "Seite nicht lesbar"`. In `_run` on a successful full run reset both and return `notice=""`. An ok normal run returns `notice=f"Voller Lauf {n}-mal in Folge gescheitert, zuletzt: {error}"` when `st["full_failures"] >= FULL_FAILURES_BEFORE_NOTICE`, else `None`. `_state_for` default dict gets the two new keys.
- [ ] **Step 3: Failing tests in `tests/test_health.py`:**
  - `test_inventory_notice_opens_housekeeping_problem_for_the_search`: text → problem `kind == "housekeeping"`, `subject == search name`, `detail` starts with `Bestandsabgleich: `; calling again with another text does not create a second row.
  - `test_empty_notice_closes_it_and_none_leaves_it`: `None` → still open; `""` → closed.
  - `test_sync_searches_closes_inventory_problem_of_removed_search_only`: open housekeeping problems with subject `"s1"` and subject `""`, plus a fetch problem for `"s1"`; `sync_searches(store, source, ["s2"])` → only the `""` housekeeping problem remains.
- [ ] **Step 4: Implement in `health.py`.** `set_inventory_problem` via `_open`/`_close` (kind `housekeeping`, subject = search name, detail `f"Bestandsabgleich: {notice}"`). `sync_searches` additionally closes `housekeeping` problems whose subject is non-empty and not in `search_names`.
- [ ] **Step 5: Failing tests in `tests/test_runner.py`:**
  - `test_notice_on_ok_result_opens_problem_and_empty_notice_closes_it`: complete fake source returning an ok `FetchResult` with `notice="x"` → `store.problems(name)` has the housekeeping problem for `"s1"`; next cycle with `notice=""` → none.
  - `test_notice_is_ignored_on_failed_result_and_none_changes_nothing`: failed result with `notice="x"` → no housekeeping problem; with an open problem, an ok result with `notice=None` leaves it open.
- [ ] **Step 6: Implement in `runner._run_search`:** after `health.evaluate_fetch`, `if outcome == "ok": health.set_inventory_problem(self.store, name, label, result.notice, finished)`.
- [ ] **Step 7: Docs.** README (German): one paragraph in the inberlinwohnen section and in the health/problem description. CLAUDE.md: `FetchResult.notice` in "How a source plugs in", the counter in the inberlinwohnen section, the reuse of kind `housekeeping` with subject = search name under "Health rules" (incl. why: table allows three kinds; both mean "the gone-comparison is not reliable right now"), and the `sync_searches` behaviour.
- [ ] **Step 8: Run** full suite and `py_compile` → all pass. **Commit** `Report repeatedly failing full runs as a problem`.

---

### Task 3: New rows inherit hidden/seen from their group

**Files:**
- Modify: `app/collector/store.py` (`upsert_listings`, insert path only), `tests/test_store_grouping.py`, `CLAUDE.md`

**Interfaces:**
- Consumes: `matching.match_key`, columns `listings.match_key`, `hidden_at`, `seen_at`.

- [ ] **Step 1: Failing tests in `tests/test_store_grouping.py`** (follow the helpers already in that file for two rows with the same `match_key`, e.g. a `howoge-…` row and an `inberlinwohnen-…` row whose URL points to the same `howoge.de/…` object):
  - `test_new_row_inherits_hidden_from_its_group`: direct row stored and hidden via `Store.hide`; portal row arrives later → its `hidden_at` equals the direct row's; the flat is not in `visible_listings()`.
  - `test_hidden_flat_stays_hidden_after_the_hidden_row_is_pruned`: as above, then the direct row goes gone and `prune` runs 31 days later (direct row deleted), portal row still active → not in `visible_listings()`.
  - `test_new_row_inherits_seen`: direct row marked seen; portal row arrives → has the same `seen_at`; after the direct row is pruned the flat is visible with `is_new` False.
  - `test_inherits_latest_value_of_several_rows_and_leaves_them_untouched`: write two existing rows of one group with different `hidden_at`/`seen_at` directly via SQL (one of them NULL for `seen_at`); a third row arrives → gets the later non-null value of each; the two existing rows are unchanged.
  - `test_row_without_group_or_with_clean_group_inherits_nothing`: both columns NULL.
  - `test_existing_row_update_does_not_inherit`: portal row exists un-hidden... (not possible to diverge via `hide`, which hides the group) — instead: two rows of a group, set `hidden_at` on one via SQL only; upserting the other again (update path) leaves its `hidden_at` NULL. Pins "insert path only".
- [ ] **Step 2: Run** → the new tests fail.
- [ ] **Step 3: Implement.** In the insert branch, before the INSERT: `SELECT MAX(hidden_at), MAX(seen_at) FROM listings WHERE match_key = ?` (ISO timestamps sort as text; `MAX` ignores NULL) and write both into the new row. Same transaction. `new_count` unchanged.
- [ ] **Step 4: Docs.** CLAUDE.md, "Grouping via `match_key`": one sentence on inheritance and why (the 30-day prune of the hidden row would otherwise bring the flat back).
- [ ] **Step 5: Run** full suite and `py_compile` → all pass. **Commit** `Inherit hidden and seen state within a match_key group`.
