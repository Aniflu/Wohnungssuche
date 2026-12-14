# Nacharbeiten Sammel-Kern und neue Quellen – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Die beim Ausrollen liegengebliebenen Punkte schließen: stille Ausfälle bei Gewobag/HOWOGE, Zustandsanzeige ohne Läufe, Konfigurationsprüfung, Schutz vor falschem „weg“, Stichwortfilter.

**Architecture:** Kleine, getrennte Änderungen an bestehenden Modulen in `app/collector/`; keine neuen Module außer Hilfsfunktionen.

**Tech Stack:** Python 3.12, requests, beautifulsoup4, Flask, sqlite3, pytest.

**Spec:** Die Punkte stammen aus den Abschlussprüfungen vom 2026-12-14 (Liste in den Projekt-Notizen); Entscheidungen des Nutzers vom 2026-12-14 (Frage-Dialog): (a) Gewobag-Einzelseite prüfen, bevor eine Wohnung als weg gilt; (b) „temporary“ in den Stichwortfilter; (c) 30-%-Bremse für die nächtliche Einzelprüfung bei Kleinanzeigen und ImmoScout24. Grundregeln: `docs/superpowers/specs/2026-12-14-sammel-kern-design.md` („im Zweifel behalten“, kein stiller Ausfall).

## Global Constraints

- Keine neuen Laufzeit-Abhängigkeiten; Tests ohne Netz.
- `fetch`/`check_alive` werfen nie; nichts wird in einem Lauf, der nicht „ok“ ist, als weg markiert.
- Kein eigenes `Accept-Encoding`; keine geteilte `requests.Session` über Abrufe hinweg.
- Bestehende Tests bleiben grün, außer wo ein Task ausdrücklich ein Verhalten ändert (dann Test anpassen und im Bericht nennen).
- Log-Zeilen/Kommentare Deutsch, Präfix `[<quelle>] …`.
- Tests: `python3 -m pytest -q` vom Repo-Wurzelverzeichnis.

## Review Focus

1. Gewobag: Wohnung fehlt in der Suche, Einzelseite antwortet 200 mit Merkmal → bleibt aktiv; 404 → weg; Fehler/kein Merkmal → bleibt (unknown).
2. 30-%-Bremse: greift nur, wenn mehr als 30 % UND mindestens 3 Inserate auf einmal weg wären; dann nichts markiert, Störung „housekeeping“.
3. Quelle ohne Suchen oder ohne Lauf seit langer Zeit → `/api/health` meldet sie als nicht gesund.
4. Stichwortfilter: „Unbefristeter Mietvertrag“, „unmöbliert“, „WG-geeignet“ bleiben drin; „Temporary Flat“, „befristet“, „möbliert“ fliegen raus.
5. Gewobag-Seite mit Karten, von denen keine lesbar ist → nicht ok (kein stiller Totalausfall).

---

### Task 1: Quellen gegen stille Ausfälle härten

**Files:** Modify `app/collector/sources/gewobag.py`, `howoge.py`, `immoscout24.py`, `adler.py`, `vonovia_api.py`; Tests in den jeweiligen `tests/test_source_*.py`.

**Interfaces:**
- Produces: `gewobag.check_alive(listing: dict) -> "alive" | "gone" | "unknown"` (für Task 2).

Vorgaben:
- **Gewobag `_parse_cards`/`_parse_page`:** Karten (`article.gw-offer`) zählen; Parse-Fehler einzelner Karten → eine WARNING mit Anzahl (statt DEBUG). Karten vorhanden, aber keine lesbar → `page_ok=False` + WARNING.
- **Gewobag `fetch`:** Ist nach `MAX_PAGES` Seiten noch ein Weiter-Link da → nicht ok (`page_ok=False`, WARNING „mehr als 10 Seiten“), damit der Bestandsabgleich nie auf einer abgeschnittenen Liste läuft. Kein `time.sleep` nach der letzten Seite.
- **`gewobag.check_alive`:** ein `requests.get(listing["url"], headers=HEADERS, timeout=20)`; 404 → „gone“; 200 und `class="angebot-image"` im Text → „alive“; alles andere und Ausnahmen → „unknown“. (Merkmal belegt in CLAUDE.md: `angebot-image` erscheint nur auf der Einzelseite.)
- **HOWOGE `parse`:** Objekte vorhanden, aber keines lesbar (Ausnahme oder fehlende `uid`) → `page_ok=False`; unlesbare → eine WARNING mit Anzahl (statt DEBUG). Objekte, die nur wegen Zimmer/WBS-Filter rausfallen, sind lesbar.
- **ImmoScout24 `parse`:** Einträge mit anderem `type` als `EXPOSE_RESULT` still überspringen (weder lesbar noch unlesbar); „Einträge da, aber kein lesbarer EXPOSE_RESULT“ bleibt nicht ok.
- **Adler:** Link mit `urllib.parse.urljoin(ORIGIN, href)`; doppelte `data-object-id` in einer Seite nur einmal als Inserat aufnehmen.
- **Vonovia/Deutsche Wohnen:** `strasse`/`plz`/`ort` mit Wert `null` ergeben keinen Text „None“ in `location`.

- [ ] **Step 1:** Je Punkt einen Test schreiben (Namen frei, Aussagen wie oben; für Gewobag die vorhandenen Testdaten in `tests/fixtures/gewobag_*.html` nutzen, für kaputte Karten eine Karte aus der Fixture per Ersetzung unbrauchbar machen), laufen lassen → FAIL.
- [ ] **Step 2:** Umsetzen, Einzeltests und ganze Suite grün.
- [ ] **Step 3: Commit** – `Make Gewobag, HOWOGE and friends fail loudly on unreadable pages`.

### Task 2: Schutz vor falschem „weg“

**Files:** Modify `app/collector/store.py` (`mark_missing`), `app/collector/presence.py`, `app/collector/runner.py`; Tests `tests/test_store_listings.py`, `tests/test_presence.py`, `tests/test_runner.py`.

**Interfaces:**
- Consumes: `gewobag.check_alive` (Task 1); allgemein: ein Quellen-Modul mit `INVENTORY_MODE == "complete"` UND Funktion `check_alive`.
- Produces: `store.mark_missing(source, present_ids, now, keep_fn=None) -> list[str]`; `presence.apply_complete_cycle(store, source, results, now, check_alive=None)`; `presence.MAX_GONE_SHARE = 0.3`, `presence.MIN_GONE_FOR_BRAKE = 3`.

Vorgaben:
- **Einzelseite vor „weg“ (complete-Quellen mit `check_alive`):** Erreicht ein Inserat in `mark_missing` die Schwelle `MISSED_RUNS_UNTIL_GONE`, wird `keep_fn(row)` gefragt (Zeile mit mindestens `id`, `url`, `source`). Rückgabe True → bleibt `active`, `missed_runs` wird auf 0 gesetzt (nächste Prüfung frühestens nach zwei weiteren fehlenden Durchläufen). `keep_fn` ist True bei „alive“ und „unknown“ (im Zweifel behalten), False nur bei „gone“. `keep_fn` darf nicht innerhalb der Datenbank-Transaktion Netzwerk aufrufen: Kandidaten erst lesen, außerhalb prüfen, dann schreiben. INFO-Log je behaltenem Inserat („Inserat fehlt in der Suche, Einzelseite noch erreichbar – bleibt“).
- `runner.run_cycle` übergibt `check_alive=getattr(module, "check_alive", None)` an `apply_complete_cycle`, nur für complete-Quellen. Für Quellen ohne `check_alive` ändert sich nichts.
- **30-%-Bremse in `run_housekeeping`** (partial-Quellen): Wären am Ende `len(gone) > MAX_GONE_SHARE * Zahl der geprüften aktiven Inserate` UND `len(gone) >= MIN_GONE_FOR_BRAKE`, wird nichts markiert; Ergebnis unzuverlässig mit Grund „<n> von <m> wären weg – Bremse“, damit die vorhandene housekeeping-Störung aufgeht. Prüfung vor der bestehenden Abschluss-Kontrolle oder danach – beides ist ok, Hauptsache vor `mark_gone`.
- **Nachtprüfung mit Ausnahme:** In `runner._housekeeping` den Nacht-Stempel (`last_housekeeping_label`) auch setzen, wenn `run_housekeeping` eine Ausnahme wirft (try/finally), damit sie nicht alle 30 s neu startet; die Ausnahme wird geloggt.

Tests (Aussagen):
- `mark_missing` mit `keep_fn` → True: Inserat bleibt active, `missed_runs == 0`; → False: gone; ohne `keep_fn`: Verhalten wie bisher.
- `apply_complete_cycle` mit `check_alive` „alive“/„unknown“ → nicht weg, „gone“ → weg; `check_alive` wird nur für Inserate an der Schwelle aufgerufen.
- Runner: Gewobag-artige Fake-Quelle mit `check_alive` → wird übergeben; Quelle ohne → nicht.
- Bremse: 10 aktive, 4 wären weg → nichts markiert, unzuverlässig; 10 aktive, 2 wären weg → markiert (unter Mindestzahl); 2 aktive, 2 weg → markiert.
- Runner: `run_housekeeping` wirft → Stempel gesetzt, zweiter Takt in derselben Nacht startet keine Prüfung.

- [ ] **Step 1:** Tests schreiben → FAIL. **Step 2:** Umsetzen → grün. **Step 3: Commit** – `Keep listings whose page is still online and brake mass removals`.

### Task 3: Zustandsanzeige, Konfiguration, Datenbankstart

**Files:** Modify `app/collector/health.py`, `app/collector/runner.py`, `app/collector/config.py`, `app/collector/store.py`; Tests `tests/test_health.py`, `tests/test_config.py`, `tests/test_store_runs.py` o. ä.

Vorgaben:
- **Quelle ohne Suchen:** `health.report` meldet `healthy: false` und ein Problem `{"kind": "config", "subject": "", "detail": "Keine Suche konfiguriert"}` in der Liste (nicht in der Datenbank).
- **Quelle ohne frischen Lauf:** `health.report` bekommt optional `now` und die Einstellungen je Quelle (oder der Runner öffnet ein Problem – Bauende entscheiden, Hauptsache getestet): Liegt der letzte Lauf einer Suche außerhalb der Nachtruhe mehr als `max(3 × Intervall, 30 min)` aktive Zeit zurück (`clock.active_minutes_between`), ist die Quelle nicht gesund mit Grund „Seit <n> Minuten kein Abruf“.
- **Altes Feld `"source": "gewobag"`:** `settings()` filtert solche Suchen nur für `source == "kleinanzeigen"` heraus; in anderen Dateien bleiben sie.
- **`source` Pflicht:** `validate_config(cfg, source)` und `settings(cfg, source)` ohne Standardwert; alle Aufrufer übergeben ihn bereits (prüfen).
- **Zahlen:** `check_interval_seconds` muss endlich sein (`math.isfinite`), NaN/Infinity werden abgelehnt.
- **`housekeeping_hour`** muss innerhalb der Nachtruhe (`quiet_hours` der Datei oder Standard 22–6) liegen, sonst Fehlertext („… liegt außerhalb der Nachtruhe und würde nie ausgeführt“).
- **Datenbankstart:** In `Store.__init__` das Umschalten auf WAL bei `database is locked` bis zu 10-mal mit 0,5 s Pause wiederholen (`sleep_fn` injizierbar oder Modulkonstante für Tests).

- [ ] **Step 1:** Tests → FAIL. **Step 2:** Umsetzen → grün. **Step 3: Commit** – `Report idle sources and tighten config checks`.

### Task 4: Stichwortfilter

**Files:** Modify `app/collector/filters.py`; Tests `tests/test_filters.py` (oder bestehende Filtertests).

Vorgaben:
- `"temporary"` in `DEFAULT_EXCLUDE_KEYWORDS` aufnehmen (gilt damit für Kleinanzeigen und ImmoScout24).
- Stichwörter, die mit einem Buchstaben beginnen, greifen nur am Wortanfang (kein Buchstabe direkt davor, nach `_normalize`): „unbefristet“ trifft nicht „befristet“, „unmoebliert“ nicht „moebliert“. Stichwörter, die mit Leerzeichen beginnen (z. B. `" months"`), behalten ihr bisheriges Verhalten.
- `"in wg"` trifft nicht, wenn direkt `"-geeign"`/`" geeign"` folgt (WG-geeignete Wohnung).
- Ausschlüsse je Aufruf von `apply_keyword_filter` als eine INFO-Zeile zusammenfassen („<n> Inserate per Stichwort ausgeschlossen: <wort> ×k, …“); Einzelzeilen bleiben DEBUG.
- **Gegenprobe mit echten Daten (Pflicht, Ergebnis in den Bericht):** Mit den Dateien `.superpowers/sdd/2026-12-14-nacharbeiten/server_listings.json` (55 gespeicherte Inserate, Felder `title`, `description`, `source`) und `.../legacy_listings.json` (105 alte Kleinanzeigen-Inserate) für jede Quelle mit Standardliste (kleinanzeigen: `DEFAULT_EXCLUDE_KEYWORDS`; immoscout24: deren eigene Liste) vergleichen, welche Inserate alter vs. neuer Filter ausschließt. Jede Änderung einzeln im Bericht mit Titel auflisten. Die Dateien nicht einchecken.

Tests: „Unbefristeter Mietvertrag“ bleibt; „befristet bis 2027“ fliegt; „unmöbliert“ bleibt; „voll möbliert“ fliegt; „Temporary Flat in Wedding“ fliegt; „4-Zimmer-Wohnung in WG-geeigneter Lage“ bleibt; „Zimmer in WG frei“ fliegt; INFO-Zeile mit Anzahl.

- [ ] **Step 1:** Tests → FAIL. **Step 2:** Umsetzen + Gegenprobe → grün. **Step 3: Commit** – `Match exclusion keywords at word starts and add temporary`.

### Task 5: Dashboard-Meldungen und Doku

**Files:** Modify `app/templates/index.html` (`saveConfig`), `README.md`, `CLAUDE.md`; Test `tests/test_dashboard.py` falls sinnvoll.

Vorgaben:
- `saveConfig`: JSON-Fehler beim Parsen → „Ungültiges JSON: …“; Fehler beim Senden (Netzwerk) → „Speichern fehlgeschlagen: …“; Ablehnung durch den Server → wie bisher „Nicht gespeichert: …“.
- README: Hinweis zu Vonovia/Deutsche Wohnen (Zugangsschlüssel, vom Nutzer erlaubt, Mindesttakt 900 s) in einem Satz.
- CLAUDE.md: alle Verhaltensänderungen aus Tasks 1–4 nachziehen (Gewobag-Einzelseite vor „weg“, 30-%-Bremse mit Mindestzahl 3, Zustand bei Quelle ohne Suche/ohne Lauf, Filter am Wortanfang + „temporary“, Pflicht-`source`, housekeeping_hour-Prüfung, WAL-Wiederholung). Was der Code tut, nicht was geplant war.

- [ ] **Step 1:** Umsetzen; `python3 -m pytest -q` grün; gerenderte Startseite: Skript mit `node --check` prüfen, falls `node` vorhanden.
- [ ] **Step 2: Commit** – `Clearer config save errors and document the follow-up fixes`.

### Task 6: Ausrollen (Controller, nach Go des Nutzers)

- [ ] Merge nach `main`, Push, `ssh homeserver 'cd /opt/wohnungsmonitor-docker && git pull && docker compose up -d --build'`; prüfen: alle Quellen gesund, keine Tracebacks, Gewobag-Lauf ok.
