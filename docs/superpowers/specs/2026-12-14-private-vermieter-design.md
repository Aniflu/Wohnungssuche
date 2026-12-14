# Private Großvermieter als Quellen (Vonovia, Deutsche Wohnen, Adler) – Design

## Warum

Der Sammler fragt bisher Kleinanzeigen, Gewobag, HOWOGE und inberlinwohnen ab
(die Landeseigenen sind damit abgedeckt). Die großen privaten Vermieter
inserieren zusätzlich auf eigenen Seiten; dort tauchen Wohnungen teils früher
oder nur dort auf. Recherche dazu: `docs/quellen-kandidaten-prenzlauer-berg.md`.
Genossenschaften kommen ausdrücklich später (Entscheidung des Nutzers,
2026-12-14).

## Ziele

- Drei neue Quellen: `vonovia`, `deutschewohnen`, `adler`.
- Jede Quelle liefert Wohnungen zur Miete in Berlin, gefiltert auf das
  Zielgebiet (Postleitzahlen) und die Zimmerzahl, und erkennt verschwundene
  Wohnungen wie Gewobag (Bestandsabgleich, Modus `complete`).
- Jede Quelle hat eigene Konfigurationsdatei, eigenes Feld im Dashboard,
  eigene Zustandsmeldung in `/api/health`.

## Nicht-Ziele

- Genossenschaften, Heimstaden (nur über ImmoScout24), Grand City Property
  (keine Berliner Wohnungen auf der Seite), BUWOG (Neubau/Kauf), Covivio
  (Schnittstelle liefert keine Orts-/Zimmerdaten mehr).
- Automatisches Bewerben, Benachrichtigung.
- Die drei offenen Punkte am Sammel-Kern (stiller Ausfall bei Seitenumbau usw.)
  – gehören in eine eigene Runde. Die neuen Quellen sollen sie aber nicht
  verschärfen (siehe „Stiller Ausfall“ unten).

## Anti-Ziele

- Kein Login, keine Konten bei den Vermietern.
- Kein Browser (Selenium/Puppeteer) im Container.
- Vonovia/Deutsche Wohnen nicht häufiger als etwa alle 15–20 Minuten abfragen.

## Ansätze

1. **Zwei getrennte Quellen „Vonovia“ und „Deutsche Wohnen“ mit gemeinsamem
   Unterbau, dazu „Adler“ – gewählt (Nutzer, 2026-12-14).** Jede Marke ist im
   Dashboard und in der Zustandsanzeige getrennt sichtbar; fällt eine aus, ist
   klar welche.
2. Eine Quelle „Vonovia-Gruppe“ für beide Marken – verworfen: eine
   Deutsche-Wohnen-Wohnung stünde als „Vonovia“ in der Liste, Störungen wären
   keiner Marke zuzuordnen.

## Was über die Seiten bekannt ist (geprüft 2026-12-14, ohne Browser)

### Vonovia und Deutsche Wohnen (gleiche Technik)

- Zuerst ein Zugangsschlüssel, anonym, wie ihn die Webseite selbst holt:
  `GET {origin}/api/real-estate/search-token?dataSet={dataSet}` →
  `{"token": "...", ...}`; gilt laut Vorlage 900 s. Der Nutzer hat diese
  Nutzung ausdrücklich erlaubt (2026-12-14).
- Dann die Liste mit Kopfzeile `x-von-search-token: <token>` und
  `Accept: application/json`:
  - Vonovia: `https://www.vonovia.de/api/real-estate/list`, `dataSet=vonovia`
  - Deutsche Wohnen: `https://www.deutsche-wohnen.com/api/deuwo-real-estate/list`,
    `dataSet=deuwo` (auch als Parameter in der Listen-Adresse)
- **Ohne die vollständige Parameterliste antwortet der Server mit 406.**
  Funktioniert hat:
  `rentType=miete&city=Berlin&immoType=wohnung&priceMax=9999&sizeMin=0&minRooms=1&floor=Beliebig&subsidizedHousingPermit=egal&disabilityAccess=egal&balcony=egal&furnished=0&seniorFriendly=0`
  plus bei Vonovia `&locationDisplay=Berlin&lift=0&parking=0&cellar=0&garden=0`,
  bei Deutsche Wohnen `&dataSet=deuwo`; dann `&limit=50&offset=N`.
- Antwort: `{"paging": {"info": {"count": 81, "limit": 50}}, "results": [...]}`.
  Blättern, bis `offset >= count` oder eine Seite weniger als `limit` liefert.
  Am 2026-12-14: Vonovia 19, Deutsche Wohnen 81 Berliner Mietwohnungen.
- Felder je Wohnung: `wrk_id`, `titel`, `strasse`, `plz`, `ort`
  (z. B. „Berlin OT Kreuzberg“), `preis` (Kaltmiete, Zahl), `groesse` (m²),
  `anzahl_zimmer`, `slug`, `preview_img_url`, `imageUrls`,
  `vermarktungsart_miete` (`"1"` = Miete), `lat`, `lng`.
- Detailseite: Vonovia `https://www.vonovia.de/zuhause-finden/immobilien/{slug}`,
  Deutsche Wohnen `https://www.deutsche-wohnen.com/mieten/mietangebote/{slug}`.
- Gespeicherte Antworten für Testdaten:
  `/private/tmp/claude-501/s/195661394399/scratchpad/hv/vonovia_list.json`,
  `…/deuwo_list.json` (nur die erste Seite à 50).

### Adler

- `GET https://www.adler-group.com/suche/wohnung?tx_adleropenimmo_filterbig%5Bsearch%5D%5Bcity%5D=Berlin`
  liefert fertiges HTML, am 2026-12-14 „13 Ergebnisse“, alle auf einer Seite
  (kein Blättern gefunden).
- Je Wohnung ein `div.single-object` mit `data-object-id`; darin `h3` (Titel),
  Link `/expose?...listing%5D=<id>&cHash=...` (Detailseite), Hintergrundbild
  in `div.single-object-preview-image` (`style="background-image: url('…')"`),
  eine Tabelle mit Straße, „74,90 qm“, „13125 Berlin“, „3 Zimmer“ und
  `<b>1.045&euro;</b>` (Preis).
- Gespeicherte Seite für Testdaten:
  `/private/tmp/claude-501/s/195661394399/scratchpad/hv/adler.html`.

## Design

### 1. Gemeinsamer Unterbau `app/collector/sources/vonovia_api.py`

- Funktion zum Abholen der Liste für eine Marke
  (`origin`, `list_path`, `data_set`, Zusatzparameter): erst Schlüssel, dann
  alle Seiten. Höchstens 10 Seiten; eine weitere Seite trotz Restbestand ist ein
  Fehler (nicht `ok`), damit der Bestandsabgleich nie auf einer
  unvollständigen Liste läuft.
- Umwandeln eines Eintrags in den gemeinsamen Inserate-Datensatz (wie bei den
  anderen Quellen: `id`, `title`, `price`, `location`, `description`, `url`,
  `image`, …). `price` als Text wie bei den anderen Quellen (z. B.
  „1.769 € kalt“); `location` = `strasse, plz ort`; `description` = Zimmer und
  Fläche.
- Einträge mit `vermarktungsart_miete != "1"` werden übersprungen.
- Eigene Sitzung (`requests.Session`) nur innerhalb eines Abrufs, damit
  Schlüssel und Liste zusammengehören; kein Wiederverwenden über Abrufe hinweg.
- Jeder Fehler (Schlüssel fehlt, HTTP ≠ 200, kein JSON, `results` fehlt) →
  `FetchResult.failed(...)`; der Fehlertext nennt den Schritt
  („Zugangsschlüssel“ / „Liste Seite N“) und den HTTP-Status.

### 2. Quellen `vonovia.py`, `deutschewohnen.py`

- Dünne Module: `NAME`, `INVENTORY_MODE = "complete"`, `parse`, `fetch`, die den
  Unterbau mit ihren Marken-Werten aufrufen.
- IDs: `vonovia-<wrk_id>`, `deutschewohnen-<wrk_id>`.
- `page_ok` = Antwort ist ein JSON-Objekt mit Liste `results`.
- `raw_count` = Zahl der Berliner Mietwohnungen vor eigenen Filtern.

### 3. Quelle `adler.py`

- `NAME = "adler"`, `INVENTORY_MODE = "complete"`, ID `adler-<data-object-id>`.
- Parsen nach Struktur (wie bei Kleinanzeigen), nicht nur nach Klassen-Namen,
  wo es sich anbietet; Fläche/Zimmer/PLZ aus der Tabelle per Muster
  („… qm“, „5-stellige PLZ …“, „… Zimmer“).
- `page_ok` = die Ergebniszeile („… Ergebnisse …“) oder das Suchformular ist
  vorhanden. Eine Seite ganz ohne diese Merkmale (Fehlerseite, Umbau) ist nicht
  `ok`.
- Absolute Links: relative `/expose?...` auf `https://www.adler-group.com`
  ergänzen, `&amp;` entschlüsseln.

### 4. Filter (für alle drei gleich)

- Konfigurationsfelder je Suche: `plz` (Liste von Postleitzahlen; leer oder
  fehlend = ganz Berlin), `min_rooms`, `max_rooms` (fehlend = keine Grenze),
  `exclude_keywords` (wie Gewobag: Standard leer).
- Gefiltert wird lokal; an die Schnittstelle gehen nur die festen Parameter
  oben (damit der Bestandsabgleich immer den ganzen Berliner Bestand sieht).
- Standard-Postleitzahlen (Vorschlag, großzügig um Prenzlauer Berg; Nutzer kann
  im Dashboard ändern):
  Prenzlauer Berg 10405, 10407, 10409, 10435, 10437, 10439;
  Mitte 10115, 10117, 10119, 10178, 10179;
  Wedding/Gesundbrunnen 13347, 13349, 13351, 13353, 13355, 13357, 13359;
  Pankow/Weißensee/Heinersdorf 13086, 13088, 13089, 13156, 13158, 13187, 13189;
  Friedrichshain 10243, 10245, 10247, 10249;
  Lichtenberg (nah) 10365, 10367, 10369.
- Standard-Zimmer: `min_rooms: 3`.

### 5. Bestandsabgleich

- Wie Gewobag/HOWOGE (`complete`): Was in zwei vollständig erfolgreichen
  Durchläufen fehlt, wird `gone`. Grundlage ist der ganze Berliner Bestand der
  Quelle (vor den eigenen Filtern) – über `present_ids` im `FetchResult`, wie
  bei inberlinwohnen. Damit wird eine Wohnung nicht „weg“, nur weil der Nutzer
  den Filter enger stellt.

### 6. Stiller Ausfall

- Liefert eine Seite/Schnittstelle Einträge, aber keiner lässt sich lesen
  (alle Pflichtfelder fehlen), ist das Ergebnis nicht `ok` (`page_ok = False`)
  und wird als WARNING geloggt. Einzelne unlesbare Einträge: WARNING mit
  Anzahl, Rest wird verarbeitet.

### 7. Einbindung

- `sources/__init__.py`: drei neue Einträge.
- `config.py`: `CONFIG_FILENAMES` (`vonovia_config.json`,
  `deutschewohnen_config.json`, `adler_config.json`), `DEFAULT_CONFIGS` mit je
  einer Suche (Postleitzahlen und Zimmer wie oben), `check_interval_seconds`:
  Vonovia und Deutsche Wohnen 1050 (≈17,5 min, mit ±30 % Streuung etwa
  12–23 min), Adler 600.
- Dashboard (`index.html`): Bezeichnungen „Vonovia“, „Deutsche Wohnen“, „Adler“
  in `SOURCE_LABELS`; Konfigurationsseite bekommt die drei neuen Felder. Die
  Konfigurationsseite wird dabei aus einer Liste der Quellen erzeugt statt je
  Quelle von Hand (sie ist heute an zwei Stellen doppelt ausgeschrieben).
- CLAUDE.md und README: die drei Quellen, ihre Dateien, die Zugangsschlüssel-
  Technik samt Hinweis auf die 406-Falle.

### 8. Tests

- Ohne Netz, mit den gespeicherten Antworten als Testdaten (gekürzt/anonymisiert
  nach Ermessen, Struktur unverändert).
- Unterbau: Schlüssel holen + Liste, Blättern über mehrere Seiten, Abbruch bei
  10 Seiten → nicht ok, Schlüssel-Fehler → failed mit Schrittnamen, HTTP 406 →
  failed, `vermarktungsart_miete != "1"` übersprungen.
- Filter: PLZ-Liste, leere PLZ-Liste = ganz Berlin, Zimmergrenzen,
  `present_ids` enthält auch gefilterte Wohnungen.
- Adler: Parsen der gespeicherten Seite (13 Wohnungen, Felder korrekt,
  absolute Links), Seite ohne Merkmale → nicht ok, unlesbare Karte → übersprungen
  mit WARNING.
- Einbindung: Standard-Konfigurationen sind gültig, alle Quellen erscheinen in
  `/api/health`.

## Dem Bauenden überlassen

Signaturen im Detail, Log-Formulierungen, wie die Testdaten gekürzt werden,
Aufteilung der Tests, ob Adler `BeautifulSoup` oder Muster nutzt.

## Offene Risiken

- Vonovia/Deutsche Wohnen können die Schnittstelle jederzeit ändern; dann
  meldet die Zustandsanzeige nach 30 Minuten eine Störung.
- Sperre der IP-Adresse des Heimanschlusses durch Vonovia – betrifft nur diese
  zwei Quellen.
- Im Zielgebiet ist der Bestand gerade klein (z. B. 6 Wohnungen in 10243,
  1 in 13189) – der Nutzen zeigt sich erst über Wochen.
