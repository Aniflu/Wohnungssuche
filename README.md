# 🏠 Wohnungsmonitor

Wohnungs-Sammler (Ebay Kleinanzeigen + Gewobag + HOWOGE + inberlinwohnen.de + Vonovia + Deutsche Wohnen + Adler + ImmoScout24) mit Web-Dashboard für den Heimserver.  
Läuft als Docker-Container, Dashboard erreichbar im lokalen Netzwerk.

## Voraussetzungen

- Docker + Docker Compose installiert
- Git installiert

## Schnellstart

```bash
# 1. Repo klonen
git clone <deine-repo-url> wohnungsmonitor
cd wohnungsmonitor

# 2. Starten
docker compose up -d

# 3. Dashboard öffnen
# http://<server-ip>:5000
```

## Konfiguration

Beim ersten Start wird automatisch `data/config.json` erstellt:

```json
{
  "searches": [
    {
      "name": "Berlin – 3-5 Zimmer",
      "postal_code": "10437",
      "location_id": "3491",
      "category_id": "203",
      "radius_km": 5,
      "min_rooms": 3,
      "max_rooms": 5,
      "no_swap": true,
      "max_distance_km": 5
    }
  ],
  "check_interval_seconds": 300,
  "housekeeping_hour": 2
}
```

Änderungen an den Config-Dateien (auch über das Dashboard) werden beim nächsten Durchlauf übernommen – ein Neustart ist nicht nötig. Eine ungültige Config wird abgelehnt (Dashboard) bzw. ignoriert: der Sammler arbeitet mit der letzten gültigen Fassung weiter und meldet die Quelle als gestört (siehe `/api/health`). `max_listings_stored` und `user_agent` werden nicht mehr ausgewertet.

### Feldbeschreibung

| Feld | Typ | Beschreibung |
|---|---|---|
| `postal_code` | string | PLZ (nur für den URL-Aufbau) |
| `location_id` | string | Kleinanzeigen-interne Orts-ID |
| `category_id` | string | `"203"` = Wohnungen mieten |
| `radius_km` | int | Suchradius (5 = Minimum bei Kleinanzeigen) |
| `min_rooms` / `max_rooms` | int | Zimmeranzahl-Bereich |
| `no_swap` | bool | `true` = keine Tauschwohnungen |
| `max_distance_km` | int | Post-Filter: nur Inserate ≤ X km (aus dem Location-Text extrahiert) |
| `exclude_keywords` | string[] | Post-Filter: Inserate mit einem dieser Begriffe (Titel **und** Beschreibung, Groß-/Kleinschreibung und Umlaut-Schreibweise egal) werden verworfen. Default: `wg-zimmer`, `wg zimmer`, `in wg`, `private room`, `privatzimmer`, `zwischenmiete`, `untermiete`, `befristet`, `befristung`, `nachmiete`, `auf zeit`, `zeitmiete`, `zwischenmieter`, `temporär`, `temporaer`, `temporary`, `sublease`, `sublet`, ` months`, `eine woche`, ` a week`, `möbliert`, `moebliert`, `furnished` – Ein Treffer direkt hinter der Verneinung „un“ zählt nicht (`befristet` trifft „unbefristet“ nicht, `möbliert` nicht „unmöbliert“; Komposita wie „vollmöbliert“ treffen weiter; „in wg“ trifft nicht „WG-geeignet“). Kleinanzeigens Zimmer-/Tausch-Filter schließt WG-Zimmer und Zwischenmiete/Untermiete nicht zuverlässig aus, da sie zur selben Kategorie zählen und die Zimmerzahl der Gesamtwohnung angeben. Leere Liste `[]` deaktiviert den Filter. |
| `exclude_title_keywords` | string[] | Post-Filter nur gegen den **Titel**: verwirft Gesuche (jemand sucht eine Wohnung), die Kleinanzeigen unzuverlässig zwischen die Angebote mischt. Default: `gesuch`, `gesucht`, `suche `, `suchen `, `sucht `. Bewusst nicht gegen die Beschreibung, weil „Sie suchen …" dort häufiger Werbetext ist. Leere Liste `[]` deaktiviert den Filter. |
| `source` | string | Legacy-Feld: Suchen mit `"source": "gewobag"` in `config.json` werden übersprungen (Warnung im Log). Gewobag-Suchen gehören in `data/gewobag_config.json` (siehe unten). |

**`postal_code` + `location_id` ermitteln:** Auf kleinanzeigen.de → Wohnungen mieten → Ort/PLZ eingeben → Filter setzen. Aus der Browser-URL `c{category_id}l{location_id}r{radius_km}` ablesen (z.B. `c203l3491r5`).

Ältere Konfigurationen mit `city_id` + `min_price`/`max_price`/`keywords` werden weiterhin unterstützt (Fallback), liefern aber ohne `location_id` oft ungenaue Ergebnisse.

Der Sammler pausiert außerdem automatisch zwischen 22:00 und 06:00 Uhr (Nachtruhe) und variiert das Check-Intervall um ±30 %, um kein festes Abfragemuster zu erzeugen. `housekeeping_hour` muss innerhalb der Nachtruhe liegen; eine Config mit einer Stunde außerhalb wird als ungültig abgelehnt, weil die nächtliche Prüfung sonst nie liefe.

### Gewobag konfigurieren

Gewobag hat eine eigene Konfigurationsdatei, `data/gewobag_config.json` (analog zu HOWOGE, siehe unten), und einen eigenen Tab im Dashboard-Konfigurationsbereich. Sie wird beim ersten Start automatisch mit einem Beispiel-Suchauftrag angelegt und läuft im selben Sammler-Prozess wie die anderen Quellen. Optional gelten `check_interval_seconds` (Standard 300, höchstens 86400) und `quiet_hours` (Standard `[22, 6]`) auch hier.

Feld-Set pro Suche (bezirksbasiert statt radius-basiert wie bei Kleinanzeigen):

| Feld | Typ | Beschreibung |
|---|---|---|
| `bezirke` | string[] | Gewobag-interne Bezirks-Slugs, direkt aus der Filter-URL auf gewobag.de ablesbar (z.B. `pankow`, `pankow-prenzlauer-berg`, `friedrichshain-kreuzberg-friedrichshain`) |
| `zimmer_von` / `zimmer_bis` | int | Zimmeranzahl-Bereich |
| `gesamtmiete_von` / `gesamtmiete_bis` | int | Gesamtmiete-Bereich (€) |
| `gesamtflaeche_von` / `gesamtflaeche_bis` | int | Wohnfläche-Bereich (m²) |
| `objekttyp` | string[] | Default `["wohnung"]` |
| `exclude_keywords` | string[] | Wie bei Kleinanzeigen, Default hier `[]` (Gewobags "Wohnung"-Kategorie ist bereits kuratiert) |

Beispiel-Inhalt von `data/gewobag_config.json` (über den "GEWOBAG"-Tab im Dashboard editierbar):

```json
{
  "searches": [
    {
      "name": "Gewobag – Friedrichshain/Pankow",
      "bezirke": [
        "friedrichshain-kreuzberg-friedrichshain",
        "pankow",
        "pankow-prenzlauer-berg",
        "pankow-rosenthal",
        "pankow-weissensee"
      ],
      "zimmer_von": 3
    }
  ]
}
```

### HOWOGE konfigurieren

HOWOGE hat eine eigene Config-Datei `data/howoge_config.json`, einen eigenen "HOWOGE"-Tab im Dashboard und ein eigenes `check_interval_seconds` (unabhängig von `config.json`). Alle Quellen laufen im selben Sammler-Prozess, ein Fehler in einer Quelle stoppt die anderen nicht.

| Feld | Typ | Beschreibung |
|---|---|---|
| `kiez` | string[] | Berlin-Bezirksnamen (z.B. `"Friedrichshain-Kreuzberg"`, `"Mitte"`, `"Pankow"`), wird serverseitig an HOWOGEs API übergeben |
| `wbs` | string | `"ja"` / `"nein"`, lokal gefiltert über das Feld `wbs` jedes Inserats (der Server ignoriert den Parameter) |
| `min_rooms` / `max_rooms` | int | Zimmeranzahl-Bereich – clientseitiger Post-Filter, da HOWOGEs API nur exakte Zimmerzahlen akzeptiert, keine Bereiche |
| `check_interval_seconds` | int | Eigenes Poll-Intervall, unabhängig vom Kleinanzeigen/Gewobag-Intervall |

Beispiel-Inhalt von `data/howoge_config.json`:

```json
{
  "searches": [
    {
      "name": "Berlin – 3 Zimmer",
      "kiez": ["Friedrichshain-Kreuzberg", "Mitte", "Pankow"],
      "min_rooms": 3,
      "max_rooms": 6,
      "wbs": "nein"
    }
  ],
  "check_interval_seconds": 300
}
```

### inberlinwohnen.de konfigurieren

[inberlinwohnen.de](https://www.inberlinwohnen.de/wohnungsfinder/) sammelt die Angebote der landeseigenen Gesellschaften (degewo, Gewobag, HOWOGE, WBM, Stadt und Land, berlinovo, GESOBAU). Die Quelle hat eine eigene Config-Datei `data/inberlinwohnen_config.json`, einen eigenen Abschnitt im Dashboard und ein eigenes `check_interval_seconds`. Sie dient als zusätzliches Netz: Wohnungen, die Gewobag oder HOWOGE selbst ebenfalls melden, erscheinen im Dashboard nur einmal (Zusammenfassen über den Anbieter-Link, bevorzugt wird die Zeile der Direktquelle); ein Löschen blendet beide aus.

| Feld | Typ | Beschreibung |
|---|---|---|
| `bezirke` | string[] | Berliner Bezirksnamen (z.B. `"Friedrichshain-Kreuzberg"`, `"Mitte"`, `"Pankow"`), Groß-/Kleinschreibung egal. Nur ganze Bezirke, keine Ortsteile. Ohne Angabe: alle Bezirke |
| `zimmer_von` / `zimmer_bis` | number | Zimmeranzahl-Bereich (Kommazahlen wie `2,5` werden gelesen) |
| `wbs` | string | `"ja"` / `"nein"`: nur Wohnungen mit bzw. ohne WBS-Pflicht |
| `gesamtmiete_bis` | number | Obergrenze der Gesamtmiete in Euro |
| `exclude_keywords` / `exclude_title_keywords` | string[] | Stichwort-Filter wie bei den anderen Quellen. Für diese Quelle standardmäßig leer (das Portal führt nur Angebote; die Standard-Titelbegriffe wie „gesucht“ hätten z. B. „Nachmieter gesucht – Familienwohnung“ verworfen) |
| `check_interval_seconds` | int | Eigenes Poll-Intervall |

Alle Filter laufen im Sammler, nicht beim Portal. Ein nicht lesbares Feld einer Wohnung (z. B. unlesbare Zahl) lässt die Wohnung im Zweifel drin.

Beispiel-Inhalt von `data/inberlinwohnen_config.json`:

```json
{
  "searches": [
    {
      "name": "Landeseigene – ab 3 Zimmer",
      "bezirke": ["Friedrichshain-Kreuzberg", "Mitte", "Pankow"],
      "zimmer_von": 3,
      "wbs": "nein"
    }
  ],
  "check_interval_seconds": 300
}
```

Hinweise:

- Erwartet wird **eine** Suche. Das Portal liefert den gesamten Bestand (mehrere hundert Wohnungen, rund 55 Seiten) unabhängig von der Suche; mehrere Suchen laden die Seiten je Suche erneut.
- Normale Läufe holen nur die ersten beiden Seiten (die neuesten Wohnungen). Ein **voller Lauf** über alle Seiten findet einmal pro Kalendertag statt, nach jedem Neustart des Sammlers und nach einer Änderung der Suche; jeder erfolgreiche Lauf, normal oder voll, meldet die Anwesenheit über die Id-Liste des Portals (`present_ids`); der volle Lauf erneuert nur, welche Wohnungen zu den Filtern passen. Fehlt eine Wohnung in der Id-Liste, kann sie daher schon nach zwei aufeinanderfolgenden normalen Durchgängen als verschwunden gelten, ohne den täglichen vollen Lauf abzuwarten. Scheitert ein voller Lauf, kommt der nächste Versuch frühestens nach einer Stunde. Auch ein Lauf, bei dem sich der Bestand während des vollen Laufs ändert, gilt als unsicher und wird so wiederholt. Ein voller Lauf bricht nach 10 Minuten als zu langsam ab (`FULL_RUN_BUDGET_SECONDS`) und wird wie ein gescheiterter Lauf behandelt. Der Zustand dazu liegt im Arbeitsspeicher.
- Scheitern die vollen Läufe einer Suche dreimal in Folge, meldet der nächste normale Lauf eine Störung `housekeeping` mit dem Suchnamen als `subject` und dem Detail „Bestandsabgleich: …“: Der Abgleich auf Verschwundenes stützt sich dann nur auf veraltete Treffer. Ein geglückter voller Lauf beendet die Störung; wird die Suche umbenannt oder gelöscht, endet sie ebenfalls.
- Die IDs lauten `inberlinwohnen-<id>`.

### Vonovia, Deutsche Wohnen und Adler konfigurieren

Drei private Vermieter mit je eigener Config-Datei (`data/vonovia_config.json`, `data/deutschewohnen_config.json`, `data/adler_config.json`), eigenem Abschnitt im Dashboard und eigenem `check_interval_seconds` (Standard 1050 Sekunden bei Vonovia und Deutsche Wohnen, 600 bei Adler). Vonovia und Deutsche Wohnen holen für jeden Abruf einen Zugangsschlüssel vom Portal; das ist mit dem Nutzer so vereinbart, deshalb lehnt der Sammler für beide einen `check_interval_seconds` unter 900 Sekunden ab. Die Dateien werden beim ersten Start mit dem Gebiet „Prenzlauer Berg und Umgebung“ und mindestens 3 Zimmern angelegt. Jeder Abruf liefert den ganzen Berliner Mietbestand des Vermieters; gefiltert wird im Sammler.

| Feld | Typ | Beschreibung |
|---|---|---|
| `plz` | string[] | Postleitzahlen, die gewünscht sind. Leer oder fehlend: ganz Berlin |
| `min_rooms` / `max_rooms` | number | Zimmeranzahl-Bereich; fehlt eine Grenze, gilt sie nicht. Ist die Zimmerzahl eines Inserats unbekannt, bleibt es drin |
| `exclude_keywords` / `exclude_title_keywords` | string[] | Stichwort-Filter wie bei den anderen Quellen, Standard leer |
| `check_interval_seconds` | int | Eigenes Poll-Intervall |

Beispiel-Inhalt von `data/vonovia_config.json` (die Postleitzahlenliste ist hier gekürzt):

```json
{
  "searches": [
    {
      "name": "Vonovia – Prenzlauer Berg und Umgebung",
      "plz": ["10405", "10407", "10409", "10435", "10437", "10439"],
      "min_rooms": 3
    }
  ],
  "check_interval_seconds": 1050
}
```

Die IDs lauten `vonovia-<id>`, `deutschewohnen-<id>` und `adler-<id>`.

### ImmoScout24 konfigurieren

Quelle über die App-Schnittstelle von immobilienscout24.de, Konfigurationsdatei `data/immoscout24_config.json`, eigener Abschnitt im Dashboard. Standard: 600 Sekunden Intervall (mindestens 430; kleinere Werte lehnt der Sammler ab und behält die letzte gültige Fassung), Gebiet „Prenzlauer Berg und Umgebung“ mit mindestens 3 Zimmern. Die Quelle ist inoffiziell; wird die App-Kennung abgelehnt, kommt HTTP 200 ohne JSON, und im Log steht eine Warnung. Dann muss die Kennung aktualisiert werden (Referenz: das Projekt Fredy, `lib/services/immoscout/mobileApi.js`).

| Feld | Typ | Beschreibung |
|---|---|---|
| `plz` | string[] | Postleitzahlen, die gewünscht sind. Leer oder fehlend: ganz Berlin |
| `min_rooms` / `max_rooms` | number | Zimmeranzahl-Bereich; fehlt eine Grenze, gilt sie nicht. Ist die Zimmerzahl eines Inserats unbekannt, bleibt es drin |
| `exclude_keywords` | string[] | Stichwörter, die im Titel oder der Beschreibung nicht vorkommen dürfen. Fehlt das Feld, gelten die Standardausschlüsse (möbliert, Zwischenmiete, WG-Zimmer, befristet u. a.) ohne „Nachmieter“ |
| `exclude_title_keywords` | string[] | Stichwörter, die im Titel nicht vorkommen dürfen. Standard leer |

Außerdem gelten auf oberster Ebene der Datei (nicht je Suche) `check_interval_seconds` (Standard 600, Minimum 430) und `housekeeping_hour` (Stunde der nächtlichen Prüfung, Standard 2).

Die Quelle liefert nur die erste Trefferseite (die 100 neuesten Inserate). Ein Inserat, das dort fehlt, gilt deshalb nicht als verschwunden; verschwundene Inserate erkennt die nächtliche Einzelprüfung. Dabei gilt ein Inserat nur bei HTTP 404 als weg; andere Antworten (Sperre, Fehler) lassen es unverändert.

Die IDs lauten `immoscout24-<id>`.

### Verschwundene Inserate und nächtliche Prüfung

Nichts wird mehr aus der Datenbank gelöscht, nur weil es fehlt: verschwundene Inserate bekommen den Status `gone` (erscheinen nicht mehr im Dashboard, kommen aber zurück, sobald sie wieder gefunden werden) und werden 30 Tage später endgültig gelöscht. Im Zweifel bleiben Daten erhalten – in einem Lauf, der nicht `ok` war, wird nie etwas als verschwunden markiert.

- **Gewobag, HOWOGE, inberlinwohnen, Vonovia, Deutsche Wohnen und Adler** liefern bei jedem Abruf den gesamten passenden Bestand (bei inberlinwohnen über die Id-Liste des Portals, siehe oben). Erreicht ein fehlendes Gewobag-Inserat die Schwelle, wird zuerst seine Einzelseite geprüft: nur eine 404-Antwort gilt als weg, alles andere behält es. Fehlt ein Inserat in zwei aufeinanderfolgenden Durchgängen, in denen jede Suche der Quelle `ok` meldete (bei inberlinwohnen zählen auch die normalen Zwei-Seiten-Durchgänge, nicht nur der tägliche volle Lauf), gilt es als verschwunden. Hat eine Quelle gar keine Suche mehr, werden ihre Inserate nach zwei Durchgängen als verschwunden markiert (umkehrbar) – bei Gewobag nur die, deren Einzelseite mit 404 antwortet.
- **Kleinanzeigen** und **ImmoScout24** zeigen nur die erste Trefferseite, daher prüft der Sammler einmal pro Nacht (innerhalb der Nachtruhe, ab `housekeeping_hour`, Standard 2 Uhr, lokale Containerzeit) jedes aktive Inserat einzeln darauf, ob es gelöscht, deaktiviert oder abgelaufen ist. Vorher läuft eine **Kontrollprobe**: Bis zu drei Inserate, die in den letzten 3 Stunden aktiver Zeit noch in den Suchergebnissen standen, müssen als online erkannt werden – sonst wird nichts markiert (z. B. bei einer IP-Sperre) und die Quelle als gestört gemeldet. Wäre am Ende etwas zu markieren, wird die neueste Kontrollanzeige noch einmal geprüft; ist sie dann nicht mehr online, wird ebenfalls nichts markiert. Pro Nacht werden höchstens max(3, 30 % der aktiven Inserate einer Quelle) als weg markiert, die am längsten nicht gesehenen zuerst; der Rest wird in der nächsten Nacht erneut geprüft (Bremse gegen Fehlalarme; die Störung `housekeeping` zeigt es an, bis eine Nacht ohne Deckel verläuft). Ergebnisse stehen in `data/crawler.log`.

### Gesundheit der Quellen (`/api/health`)

```bash
curl -s http://<server-ip>:5000/api/health
```

Je Quelle (`kleinanzeigen`, `gewobag`, `howoge`, `inberlinwohnen`, `vonovia`, `deutschewohnen`, `adler`, `immoscout24`) liefert die Antwort:

- `healthy` – `true`, solange keine Störung offen ist.
- `problems` – offene Störungen mit `kind` (`fetch`: eine Suche liefert seit über 30 Minuten aktiver Zeit und mindestens 3 Versuchen keinen gültigen Abruf, oder ihr letzter Abruf liegt länger als max(3 × Intervall, 30 Minuten) aktiver Zeit zurück – das Detail lautet dann „Seit n Minuten kein Abruf“ und wird bei jedem Aufruf neu berechnet, nicht gespeichert; `config`: die Config-Datei ist ungültig oder enthält keine Suche; `housekeeping`: die nächtliche Prüfung war unklar, bei inberlinwohnen mit Suchname als `subject` und Detail „Bestandsabgleich: …“, wenn die vollen Läufe wiederholt scheitern), `subject` (Suchname bei `fetch`), `since` und `detail` (Klartext).
- `searches` – je Suche `last_run_at`, `last_outcome` (`ok`, `suspect` = HTTP 200 ohne erkennbare Trefferseite, `error`), `last_ok_at`, `last_raw_count` (Rohtreffer vor den eigenen Filtern) und `last_error`.

Eine Störung endet nur durch ihr eigenes Erfolgsereignis (nächster `ok`-Abruf der Suche, wieder gültige Config, nächster verlässlicher Nachtlauf, geglückter voller Lauf bei inberlinwohnen). Das Entstehen und Ende einer Störung steht auch im Log.

## Wächter

Der Sammler schreibt regelmäßig einen Herzschlag (`data/collector.heartbeat`): zu Beginn jedes Takts, nach jeder Suche und bei jeder Pause der nächtlichen Prüfung. Bleibt er länger als 30 Minuten aus, hängt der Sammler. Ein Wächter-Thread schreibt dann die Zeile `[ALARM] Sammler ohne Herzschlag seit N Minuten ...` ins Log und beendet den Prozess, Docker startet den Container neu. `/api/health` enthält dazu den Block `collector` mit `heartbeat_at`, `age_seconds` und `alive`. Hängt der Sammler bei jedem Start erneut, startet der Container etwa alle 30 Minuten neu; das zeigt nur das Log (`[ALARM]`-Zeilen), nicht `/api/health`.

## Updates einspielen

```bash
git pull
docker compose up -d --build
```

Die Daten in `data/` bleiben dabei erhalten (Docker Volume).

## Nützliche Befehle

```bash
# Status prüfen
docker compose ps

# Live-Logs
docker compose logs -f

# Nur Sammler-Output
docker compose logs -f | grep -v "werkzeug"

# Container stoppen
docker compose down

# Komplett neu bauen (z.B. nach requirements.txt Änderung)
docker compose up -d --build --force-recreate
```

## Projektstruktur

```
wohnungsmonitor/
├── app/
│   ├── collector/            # Sammler-Prozess (python -m collector)
│   │   ├── __main__.py       # Start: Logging, Übernahme alter Daten, Schleife
│   │   ├── runner.py         # 30-Sekunden-Takt: was ist fällig?
│   │   ├── store.py          # SQLite: Inserate, Läufe, Zustand, Störungen
│   │   ├── config.py         # Config-Dateien: Standardwerte, Prüfung, atomares Schreiben
│   │   ├── clock.py          # Nachtruhe, aktive Minuten, Nachtprüfung
│   │   ├── filters.py        # Stichwort-Filter
│   │   ├── presence.py       # Wann gilt ein Inserat als verschwunden?
│   │   ├── watchdog.py       # Wächter: beendet einen hängenden Sammler
│   │   ├── health.py         # Störungen und /api/health-Bericht
│   │   ├── matching.py       # match_key: gleiche Wohnung aus mehreren Quellen zusammenfassen
│   │   ├── migrate.py        # einmalige Übernahme der alten JSON-Dateien
│   │   └── sources/          # eine Datei je Quelle
│   │       ├── kleinanzeigen.py
│   │       ├── gewobag.py
│   │       ├── howoge.py
│   │       ├── inberlinwohnen.py
│   │       ├── vonovia_api.py   # gemeinsamer Unterbau von Vonovia und Deutsche Wohnen
│   │       ├── vonovia.py
│   │       ├── deutschewohnen.py
│   │       ├── adler.py
│   │       └── immoscout24.py
│   ├── dashboard.py          # Flask Web-Server (API über den Store)
│   └── templates/
│       └── index.html        # Dashboard UI (Mobile + Desktop)
├── tests/                    # pytest, ohne Netzwerk (python3 -m pytest -q)
├── data/                     # Laufzeit-Daten (nicht im Git)
│   ├── wohnungsmonitor.db        # SQLite-Datenbank (Inserate, Läufe, Störungen)
│   ├── config.json               # Kleinanzeigen-Konfiguration
│   ├── gewobag_config.json       # Gewobag-Konfiguration
│   ├── howoge_config.json        # HOWOGE-Konfiguration
│   ├── inberlinwohnen_config.json # inberlinwohnen-Konfiguration
│   ├── vonovia_config.json        # Vonovia-Konfiguration
│   ├── deutschewohnen_config.json # Deutsche-Wohnen-Konfiguration
│   ├── adler_config.json          # Adler-Konfiguration
│   ├── immoscout24_config.json    # ImmoScout24-Konfiguration
│   ├── collector.heartbeat       # Herzschlag des Sammlers (Zeitstempel)
│   ├── crawler.log               # gemeinsames Log aller Quellen (rotierend)
│   └── *.json.migrated           # Reste der einmaligen Übernahme alter Daten (listings.json, howoge_listings.json)
├── Dockerfile
├── docker-compose.yml
├── docker-entrypoint.sh
├── requirements.txt
├── requirements-dev.txt
└── README.md
```

Beim ersten Start mit leerer Datenbank übernimmt der Sammler vorhandene `listings.json` und `howoge_listings.json` und benennt sie in `*.migrated` um.

## Port ändern

In `docker-compose.yml` die Port-Zeile anpassen:

```yaml
ports:
  - "8080:5000"  # Dashboard dann unter :8080 erreichbar
```
