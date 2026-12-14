# Sammel-Kern – Design

## Kontext und Warum

Der Wohnungsmonitor soll bei der Berliner Wohnungssuche einen Vorsprung
verschaffen, indem er mehrere Plattformen zuverlässig in einer Liste bündelt.
Entscheidung des Nutzers (2026-12-14): **erst das zuverlässige Datensammeln,
danach GUI und Push-Benachrichtigungen** – alles andere bringt nichts, wenn
Daten fehlen oder zu spät kommen.

Auslöser: kleinanzeigen.de lieferte vom 2026-09-01 bis 2026-12-14 null Treffer,
ohne dass es auffiel (Brotli-Antwort nicht entpackbar + Seiten-Redesign; per
Hotfix `e6f8d1e` behoben). Derselbe lautlose Ausfall gab es schon vom
12.–20. Juli. Das Log meldete in beiden Fällen brav „Keine neuen Inserate“.

Daneben sechs bekannte Fehler im heutigen Aufbau (drei Prozesse, die
ungeschützt in JSON-Dateien schreiben):

1. Container-Neustart zwischen `housekeeping_hour` und 6 Uhr legt den
   Kleinanzeigen/Gewobag-Crawler ~23 h schlafen.
2. Im Dashboard gelöschte Inserate kommen beim nächsten Lauf als „NEU“ zurück.
3. Crawler und Dashboard überschreiben sich gegenseitig (Lesen–Warten–Schreiben
   ohne Sperre); eine halb geschriebene Datei wird als leere Liste gelesen und
   so zurückgespeichert.
4. „NEU“ verschwindet nach einem Crawl-Lauf (~5 min), auch ungesehen.
5. Stirbt einer der drei Prozesse, beendet der Entrypoint den ganzen Container;
   eine ungültige Config reicht für eine Neustart-Dauerschleife.
6. Die 30-%-Schutzgrenze beim Aufräumen kann dauerhaft hängen bleiben: wird
   einmal abgebrochen, ist der Anteil beim nächsten Versuch gleich oder höher.

## Ziele

- Jede Quelle wird unabhängig, regelmäßig und nachvollziehbar abgefragt; ein
  Ausfall einer Quelle ist innerhalb von höchstens 30 Minuten als **Störung**
  sichtbar – nie wieder als „keine neuen Inserate“ getarnt.
- Zustand je Inserat bleibt erhalten: ausgeblendet bleibt ausgeblendet, „neu“
  bleibt neu, bis der Nutzer es gesehen hat.
- Kein Datenverlust durch gleichzeitige Zugriffe.
- Eine neue Plattform anzubinden heißt: einen Baustein schreiben, ohne Sammel-
  Schleife, Speicher oder Dashboard anzufassen.
- Parser sind gegen gespeicherte Beispielseiten getestet.
- Das bestehende Dashboard funktioniert weiter; `index.html` bleibt bis auf
  eine eng begrenzte Ausnahme (Fehlermeldung beim Config-Speichern, siehe
  Konfiguration) unverändert.

## Nicht-Ziele (bewusst später)

- Weitere Plattformen (übrige Landeseigene, ImmoScout24 …) – eigenes
  Folgeprojekt, sobald der Kern steht. immowelt.de ist laut HOWOGE-Design
  hinter DataDome und bleibt außen vor.
- Push-Benachrichtigung für neue Wohnungen.
- Umbau der Oberfläche, Merkliste, Zugriffsschutz.

## Anti-Ziele

- Ein Kern, der bei unklarer Lage Daten löscht oder verwirft. Im Zweifel
  behalten und als unklar markieren.
- Eine Störungserkennung, die ständig falsch anschlägt (z. B. weil Gewobag mit
  den gesetzten Filtern gerade wirklich nichts hat) – sie würde ignoriert.
- Höhere Abfragelast auf kleinanzeigen.de als heute (Bot-Schutz).

## Rahmenbedingungen

- Ein Docker-Container auf dem Homeserver (`/opt/wohnungsmonitor-docker`),
  Daten in `./data` → `/data`. Deployment bleibt
  `git pull && docker compose up -d --build`.
- Python 3.12, `requests`, `beautifulsoup4`, Flask. Keine neuen
  Laufzeit-Abhängigkeiten außer der Standardbibliothek (`sqlite3`); `pytest`
  nur als Entwicklungs-Abhängigkeit.
- kleinanzeigen.de: **keine wiederverwendete `requests.Session`** und kein
  eigener `Accept-Encoding: br` (siehe CLAUDE.md).
- Bestandsdaten (aktuell 19 Inserate in `listings.json`, 3 in
  `howoge_listings.json`) und die drei Config-Dateien werden übernommen.

## Ansätze

- **A – Flicken am Bestand.** Sechs Einzelkorrekturen, JSON-Dateien und drei
  Prozesse bleiben. Schnell, aber die gemeinsame Ursache (kein gemeinsamer,
  sicherer Zustand; kopierte Schleifen je Quelle) bleibt, jede neue Plattform
  kopiert weiter.
- **B – Neuer Sammel-Kern, alte Oberfläche bleibt.** Ein Sammelprozess, SQLite
  statt JSON, Quellen als Bausteine, Gesundheitsprüfung je Quelle, Tests.
  **Gewählt** (Nutzer, 2026-12-14): behebt vier der sechs Fehler an der Wurzel
  und macht weitere Plattformen billig.
- **C – Fertiges Tool (Flathunter).** Verworfen: die landeseigenen
  Gesellschaften fehlen dort, eigenes Dashboard und Filter wären weg.

## Design

### Prozesse

Zwei statt drei: **Sammler** (`python -m collector`) und **Dashboard**. Der
bisherige eigene HOWOGE-Prozess entfällt; die Abschottung, wegen der er
eingeführt wurde, leistet jetzt der Sammler selbst: jeder Quellenlauf läuft in
einem eigenen `try/except`, ein Fehler in einer Quelle wird protokolliert und
beendet weder den Lauf der anderen Quellen noch den Prozess. Der Entrypoint
beendet den Container weiterhin, wenn ein Prozess stirbt (damit Docker neu
startet) – der Sammler ist aber so gebaut, dass Config- und Quellenfehler ihn
nicht töten.

### Speicher: `data/wohnungsmonitor.db` (SQLite, WAL-Modus)

Sammler und Dashboard greifen über **ein** Modul (`store`) zu; jede Änderung
ist eine kurze Transaktion (kein Lesen–Warten–Schreiben mehr).

`listings`
- `id` (Text, Primärschlüssel) – `kleinanzeigen-<adid>`, `gewobag-<slug>`,
  `howoge-<uid>`. Bestehende Gewobag/HOWOGE-IDs bleiben unverändert;
  Kleinanzeigen-IDs bekommen bei der Übernahme das Präfix.
- `source`, `title`, `price`, `location`, `description`, `url`, `image`,
  `search_name`
- `first_seen_at`, `last_seen_at`
- `status` – `active` oder `gone`; `gone_at`
- `seen_at` – wann der Nutzer es als gesehen markiert hat (NULL = neu)
- `hidden_at` – wann der Nutzer es ausgeblendet hat (NULL = sichtbar)

`runs` – ein Eintrag je Abruf einer Suche: `source`, `search_name`,
`started_at`, `duration_ms`, `outcome` (`ok` / `error` / `suspect`),
`http_status`, `raw_count` (vor eigenen Filtern), `kept_count`, `new_count`,
`error` (Kurztext). Einträge älter als 14 Tage werden gelöscht.

`source_state` – je Quelle: `next_due_at`, `last_housekeeping_date`.

`problems` – offene Störungen, je Eintrag: `source`, `kind` (`fetch` /
`config` / `housekeeping`), `subject` (Suchname bei `fetch`, sonst leer),
`since`, `detail` (Klartext), `last_alert_at`. Eine Quelle ist gestört, solange
sie mindestens einen Eintrag hat (siehe Gesundheit).

Kein `max_listings_stored` mehr: verschwundene Inserate werden 30 Tage nach
`gone_at` gelöscht. Ausgeblendete Inserate werden dabei genauso behandelt wie
alle anderen – sie werden weiter mitverfolgt (auch in der nächtlichen
Einzelprüfung; das sind wenige Abrufe) und erst 30 Tage nach ihrem
Verschwinden gelöscht. So bleibt die ID als Gedächtnis erhalten, solange die
Quelle das Inserat noch liefern könnte. *(Meine Festlegung.)*

### Verhalten je Inserat

- **Neu gefunden:** einfügen, `seen_at = NULL`.
- **Wieder gefunden:** nur `last_seen_at` (und geänderte Felder wie Preis)
  aktualisieren; `seen_at`/`hidden_at` bleiben. Stand es auf `gone`, wird es
  wieder `active`. (Behebt 2 und 4.)
- **„Alle gesehen“** setzt `seen_at` für alle sichtbaren neuen Inserate.
- **✕ im Dashboard** setzt `hidden_at`; das Inserat erscheint nicht mehr, auch
  wenn die Quelle es weiter liefert.
- **Verschwunden:** `status = gone`, erscheint nicht mehr im Dashboard. Das ist
  umkehrbar – damit braucht es keine 30-%-Notbremse mehr, die hängen bleiben
  kann (behebt 6). Stattdessen gilt: **verschwunden wird nur in einem Lauf
  markiert, dessen Ergebnis `ok` ist**, nie bei `error`/`suspect`.

### Quellen-Bausteine (`collector/sources/<name>.py`)

Einheitliche Schnittstelle, die der Kern aufruft:

- `fetch(search) -> FetchResult` mit `listings` (nach eigenen Filtern, im
  Schema oben), `raw_count`, `http_status` und `page_ok` (siehe Gesundheit).
- `inventory_mode`:
  - `"complete"` – ein erfolgreicher Abruf zeigt den **gesamten** passenden
    Bestand (HOWOGE, Gewobag inkl. Paginierung). „Fehlt“ wird **je Quelle**
    verfolgt, nicht je Suche: Ein Durchgang ist vollständig, wenn **alle**
    aktuell konfigurierten Suchen der Quelle `ok` waren; ein aktives Inserat
    der Quelle, das in der Vereinigung der Treffer von **zwei
    aufeinanderfolgenden vollständigen Durchgängen** fehlt, wird `gone`.
    Dafür zählt je Inserat ein Feld `missed_runs` mit (bei Wiederfinden 0).
    Damit verschwinden auch Inserate einer umbenannten oder entfernten Suche
    und übernommene Altbestände ohne passende Suche; überlappende Suchen
    flattern nicht. Hat eine Quelle gar keine Suche mehr, werden ihre Inserate
    nach zwei Durchgängen `gone`. Beim Wiederfinden wird `search_name` auf die
    (erste) Suche gesetzt, die das Inserat geliefert hat. *(Meine Festlegung.)*
  - `"partial"` – nur die erste Trefferseite (kleinanzeigen). Fehlen heißt
    nichts; stattdessen prüft `check_alive(listing) -> alive|gone|unknown`
    einmal pro Nacht jedes aktive Inserat einzeln (heutige Logik,
    3 s Pause zwischen den Abrufen). `unknown` bleibt aktiv.
    **Statt der 30-%-Notbremse eine Kontrollprobe:** Vor dem Markieren wird
    geprüft, ob der Prüfer in dieser Nacht überhaupt verlässlich ist. Als
    Kontrolle dienen bis zu drei Inserate, die im letzten Suchlauf vor der
    Nachtruhe noch in den Treffern standen (`last_seen_at` innerhalb der
    letzten 3 Stunden aktiver Zeit) – die sind um 2 Uhr mit hoher Sicherheit
    noch online. Melden **alle** Kontrollen `alive`, wird den `gone`-Ergebnissen
    der Nacht vertraut, egal wie viele es sind (auch nach zwei Wochen
    Stillstand wird so in einer Nacht aufgeräumt – Fehler 6 kann nicht mehr
    hängen). Meldet eine Kontrolle etwas anderes oder gibt es keine Kontrolle,
    wird **nichts** markiert und die Störung `housekeeping` gesetzt
    („Aufräumen unklar“); sie endet mit dem nächsten verlässlichen Nachtlauf.
    Die 30-%-Grenze entfällt. *(Meine Festlegung.)*
    **Wiederholungsprüfung am Ende** *(während der Umsetzung ergänzt)*: Wäre
    am Ende des Laufs etwas als `gone` zu markieren, wird die neueste
    Kontrollanzeige vor dem Markieren noch einmal geprüft. Meldet sie nicht
    mehr `alive`, wird **nichts** markiert und die Störung `housekeeping`
    gesetzt – so schützt die Probe auch vor einer Sperre, die erst mitten im
    Lauf beginnt.
    Inserate einer entfernten kleinanzeigen-Suche bleiben aktiv, bis die
    Nachtprüfung sie als `gone` meldet (wie heute).

Die drei bestehenden Quellen werden auf diese Schnittstelle umgezogen; ihre
Abruf-, Parse- und Filterlogik (inkl. Stichwortfilter, Distanzfilter,
Gewobag-Paginierung, HOWOGE-Zimmerfilter) wird **inhaltlich unverändert**
übernommen. HOWOGE holt seinen Bestand weiter über die Suche mit `kiez`/`wbs`
und filtert Zimmer lokal; der separate ungefilterte Abruf für das Aufräumen
entfällt (der gefilterte Abruf ist bereits der vollständige Bestand der Suche).

### Gesundheit je Quelle

Jeder Baustein meldet `page_ok`: Hat die Antwort die Merkmale einer echten
Trefferseite? Das trennt „Quelle kaputt“ von „gerade wirklich nichts da“:

- **kleinanzeigen:** `raw_count > 0`. Eine Berliner Wohnungssuche ohne einen
  einzigen Rohtreffer ist praktisch immer ein Defekt.
- **Gewobag:** die Seite enthält das Suchformular/den Ergebniscontainer der
  Mietangebote (konkreter Marker ist vom Builder an einer echten Seite
  festzulegen und per Fixture zu testen) – auch bei 0 Treffern.
- **HOWOGE:** die Antwort ist JSON mit dem Schlüssel `immoobjects`.

Ein Lauf ist `ok` (HTTP 200 und `page_ok`), `suspect` (HTTP 200, aber nicht
`page_ok`) oder `error` (Netzwerk/HTTP-Fehler/Ausnahme).

Störungen sind **einzelne Einträge mit eigener Ursache** (Tabelle `problems`),
und jede endet nur durch ihr eigenes Erfolgsereignis – ein `ok`-Abruf räumt
also weder eine ungültige Config noch ein unklares Aufräumen weg:

- **`fetch` (je Suche, nicht je Quelle):** entsteht, wenn der letzte `ok`-Lauf
  dieser Suche mehr als **30 Minuten aktiver Zeit** (Nachtruhe zählt nicht
  mit) zurückliegt und seither mindestens 3 Läufe versucht wurden. Einzelne
  500er von gewobag.de (im Log regelmäßig, jeweils ein Lauf) lösen so nichts
  aus. Endet mit dem nächsten `ok`-Lauf dieser Suche oder wenn die Suche aus
  der Config verschwindet. Eine dauerhaft leere Suche wird so nicht von einer
  zweiten, funktionierenden verdeckt.
- **`config`:** entsteht, wenn die Config-Datei der Quelle ungültig ist;
  endet, sobald sie wieder gültig gelesen wird.
- **`housekeeping`:** siehe Kontrollprobe oben; endet mit dem nächsten
  verlässlichen Nachtlauf.

Sichtbarkeit:
- `GET /api/health` liefert je Quelle: gesund/gestört, die offenen Störungen
  (Art, Suche, seit wann, Klartext) sowie je Suche den letzten `ok`-Lauf und
  die Rohtreffer des letzten Laufs.
- Entstehen und Ende jeder Störung wird als WARNING/INFO geloggt.
- **Alarm:** beim Entstehen einer Störung (und einmal täglich, solange sie
  anhält) ruft der Kern `alert(text)` auf. Der Kanal ist austauschbar und
  zurückgestellt (siehe „Zurückgestellt“); bis dahin bleibt es bei
  Log und `/api/health`.

### Ablauf (Sammler)

Eine Schleife, die alle 30 Sekunden prüft, was fällig ist – **keine langen
`sleep`s mehr**, alle Zeitpunkte stehen in `source_state` und überleben einen
Neustart (behebt 1):

- Je Quelle ist ein Abruf fällig, wenn `next_due_at` erreicht ist und keine
  Nachtruhe gilt. Nach dem Lauf: `next_due_at = jetzt + Intervall ± 30 %`.
- Nachtruhe 22–6 Uhr wie heute, aber je Quelle einstellbar
  (`quiet_hours`, Standard `[22, 6]` für alle drei Quellen – Verhalten bleibt
  also zunächst gleich).
- Nächtliche Einzelprüfung (`partial`-Quellen) ist fällig, wenn die aktuelle
  Stunde ≥ `housekeeping_hour` innerhalb der Nachtruhe liegt und
  `last_housekeeping_date` nicht die laufende Nacht ist. Ein Neustart um
  3 Uhr holt sie also nach bzw. überspringt sie, statt einen Tag zu schlafen.
- Start nach Neustart außerhalb der Nachtruhe: sofort abrufen, wenn überfällig.

### Konfiguration

Die drei Dateien (`config.json`, `gewobag_config.json`, `howoge_config.json`)
und ihre Felder bleiben, damit die drei Config-Felder im Dashboard
unverändert funktionieren. Neu:

- Jede Datei wird bei jedem Fälligkeits-Check gelesen und **geprüft** (JSON
  gültig, Objekt mit Liste `searches`, jede Suche hat `name`). Ist sie
  ungültig, arbeitet der Sammler mit der letzten gültigen Fassung weiter und
  meldet die Quelle als gestört mit dem Grund „Config ungültig“ (behebt 5).
- `POST /api/config` lehnt dieselben Fehler mit HTTP 400 und Klartext ab,
  statt sie zu speichern. Damit das sichtbar wird, gibt es **eine** eng
  begrenzte Ausnahme von „`index.html` bleibt unverändert“: `saveConfig()`
  wertet den HTTP-Status aus und zeigt bei Ablehnung den Fehlertext statt
  „✓ Gespeichert!“. Sonst keine Änderung an der Oberfläche. *(Meine
  Festlegung.)*
- `max_listings_stored` und `user_agent` werden ignoriert (letzteres wurde nie
  gelesen); der Hinweis „Crawler neu starten“ ist sachlich falsch, bleibt aber
  bis zum GUI-Projekt stehen (kein Eingriff in `index.html`).
- Dateien werden atomar geschrieben (temporäre Datei + Umbenennen).

### Dashboard-API

`dashboard.py` liest und schreibt nur noch über `store`. Die Antworten
behalten ihre Form, damit `index.html` unverändert bleibt:

- `/api/listings`, `/api/stats`: nur `status = active` und nicht
  ausgeblendet; je Eintrag `found_at` (= `first_seen_at`) und `is_new`
  (= `seen_at IS NULL`), sortiert nach `found_at` absteigend.
- `/api/mark_seen`, `/api/delete/<id>`: wie oben beschrieben.
- `/api/config`, `/api/log`: wie heute (`?source=`), plus Prüfung beim
  Speichern.
- Neu: `/api/health`.

### Übernahme der Bestandsdaten

Beim ersten Start mit leerer Datenbank liest der Sammler `listings.json` und
`howoge_listings.json` ein (`found_at` → `first_seen_at` und `last_seen_at`,
`is_new: false` → `seen_at = first_seen_at`), benennt beide Dateien in
`*.migrated` um und protokolliert die Anzahl. Einmalig, idempotent (läuft
nicht erneut, wenn die Datenbank Einträge hat oder die Dateien fehlen).

### Logging

Ein gemeinsames Log `data/crawler.log` mit Rotation (5 MB, 3 Dateien) und der
Quelle im Präfix; `/api/log?source=howoge` filtert darauf, statt eine eigene
Datei zu lesen. `howoge_crawler.log` wird nicht weitergeschrieben.

### Tests

`pytest`, ohne Netzwerk:

- Je Quelle gespeicherte echte Antworten als Fixtures (auf wenige Inserate
  gekürzt): Parser liefert die erwarteten Felder; `page_ok` ist bei einer
  echten Seite wahr, bei Datensalat und bei einer leeren/fremden Seite falsch.
  Für kleinanzeigen zusätzlich: doppelt gelistete TOP-Anzeige erscheint einmal.
- `store`: neu/wieder gefunden/ausgeblendet kommt nicht zurück/gesehen bleibt
  gesehen/`gone` und Rückkehr.
- Verschwunden-Logik: `complete` erst nach zwei vollständigen Durchgängen,
  nie nach `error`/`suspect`, entfernte Suche, überlappende Suchen; `partial`
  mit Kontrollprobe (alle Kontrollen `alive` → markieren; eine nicht oder
  keine vorhanden → nichts markieren, Störung).
- Gesundheit: 30-Minuten-Regel mit Nachtruhe je Suche, einzelner Fehler löst
  nichts aus, Erholung; `config`- und `housekeeping`-Störung werden von einem
  `ok`-Abruf nicht beendet.
- Ablauf mit künstlicher Uhr: Neustart um 3 Uhr, Neustart tagsüber mit
  überfälligem Lauf, Nachtprüfung genau einmal pro Nacht.
- Config-Prüfung und Bestandsübernahme.

### Inbetriebnahme

Auf dem Server nach dem Deploy prüfen: Übernahme-Meldung im Log,
`/api/health` zeigt drei gesunde Quellen, Dashboard zeigt die bisherigen
Einträge. Die alten Module (`crawler.py`, `gewobag.py`, `howoge_crawler.py`)
werden im selben Zug entfernt; CLAUDE.md und README werden auf den neuen
Aufbau umgeschrieben.

## Dem Builder überlassen

- Modulzuschnitt innerhalb von `app/collector/`, SQL im Detail, Indizes.
- Genaue `page_ok`-Marker für Gewobag (an echter Seite festlegen).
- Form der Fixtures und wie sie gekürzt werden.
- Schrittfolge der Umstellung, solange `main` nach jedem Schritt lauffähig ist.

## Zurückgestellt (Entscheidung des Nutzers, 2026-12-14)

- **Alarmkanal für Störungen:** wird erst angegangen, wenn der Kern sauber
  läuft – zusammen mit den übrigen Benachrichtigungen. In diesem Projekt wird
  **kein** Kanal gebaut: `alert(text)` existiert als Einhängepunkt und
  schreibt nur ins Log; Störungen sind über Log und `/api/health` sichtbar.
