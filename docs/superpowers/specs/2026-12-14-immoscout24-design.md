# ImmoScout24 als Quelle – Design

## Warum

ImmoScout24 ist in Berlin das größte Wohnungsportal: Dort inserieren die meisten
Vermieter und Hausverwaltungen, auch die, die keine eigene Angebotsseite haben
(Heimstaden, Covivio, viele kleine Verwaltungen aus dem Kiez). Inserate kommen
im Minutentakt; wer zuerst anfragt, hat die besten Chancen. Der Sammler soll
neue passende Wohnungen von dort genauso zuverlässig liefern wie von den
anderen Quellen.

Vorarbeit: Recherche und Probeabrufe vom Homeserver am 2026-12-14 (vom Nutzer
beauftragt), Vorlage für die Technik: Projekt Fredy
(`reverse-engineered-immoscout.md`, `lib/services/immoscout/mobileApi.js`;
Lizenz mit Commons Clause – nur Technik übernehmen, keinen Code).

## Ziele

- Neue Quelle `immoscout24`: neueste Berliner Mietwohnungen, gefiltert auf
  Zielgebiet (Postleitzahlen) und Zimmer, alle ~10 Minuten.
- Verschwundene Inserate werden nachts einzeln geprüft und als „weg“ markiert.
- Eigene Konfigurationsdatei, eigenes Feld im Dashboard, eigene
  Zustandsmeldung.

## Nicht-Ziele

- Doppelte zusammenführen (Vonovia/Deutsche Wohnen inserieren teils auch dort –
  dieselbe Wohnung kann zweimal erscheinen).
- Detailtexte der Inserate, Kontaktaufnahme, Bewerbung.
- Andere Immobilienarten als Mietwohnungen; Österreich.
- Login, Premium-Konto des Nutzers.

## Anti-Ziele

- Nie das Konto des Nutzers verwenden.
- Kein Browser, keine Captcha-Dienste, keine Umgehung von Sperren.
- Nicht schneller als alle 5 Minuten abfragen; keine Wiederholungsschleifen,
  die bei Fehlern nachlegen.
- Ein abgelehnter oder kaputter Abruf darf nie dazu führen, dass Inserate als
  „weg“ gelten.

## Ansätze

1. **Schnittstelle der ImmoScout24-App, neueste Inserate je Durchlauf,
   nächtliche Einzelprüfung – gewählt (Nutzer, 2026-12-14).**
2. Webseite auslesen – verworfen: starker Bot-Schutz (Fredy, Flathunter:
   nur mit Captcha-Dienst, ohne Garantie).
3. Suchauftrags-Mails per IMAP auslesen – zurückgestellt als Notlösung, falls
   die App-Schnittstelle wegfällt (langsamer, braucht Postfach-Zugang).

## Was über die Schnittstelle bekannt ist (geprüft 2026-12-14)

- Host `https://api.mobile.immobilienscout24.de`, keine Anmeldung.
- **Suche:** `POST /search/list?{Parameter}` mit JSON-Rumpf
  `{"supportedResultListType": [], "userData": {}}` und Kopfzeilen
  `User-Agent: ImmoScout_28.9_27.2_._`, `Accept: application/json`,
  `Content-Type: application/json`.
  Funktionierende Parameter:
  `searchType=region&realestatetype=apartmentrent&pricetype=calculatedtotalrent&geocodes=%2Fde%2Fberlin%2Fberlin&numberofrooms=3.0-&sorting=-firstactivation&pagenumber=1&pagesize=100`
  (`numberofrooms=<min>-` bzw. `<min>-<max>`; `pagesize` höchstens 100).
- Antwort: `totalResults` (2064), `pageSize`, `pageNumber`, `numberOfPages`,
  `resultListItems` (Liste). Einträge mit `type == "EXPOSE_RESULT"` haben
  `item` mit: `id` (Zahl als Text), `title`, `address.line`
  (z. B. „Brigitte-Reimann-Straße 10, 12629 Berlin, Hellersdorf“ oder ohne
  Straße „10405 Berlin, Prenzlauer Berg“), `attributes` (Liste von
  `{"label": "", "value": …}`; Werte mit geschütztem Leerzeichen:
  „1.303 €“, „81 m²“, „4 Zi.“ – Reihenfolge nicht verlassen, am Einheitszeichen
  erkennen), `titlePicture.preview`, `published` („vor 10 Minuten“),
  `isPrivate` (bool), `realEstateType`.
  Am 2026-12-14 reichten die neuesten 100 Inserate mehrere Tage zurück;
  27 davon lagen im Zielgebiet.
- Laut Fredy: Lehnt die Schnittstelle die App-Kennung ab, antwortet sie mit
  200, aber ohne JSON.
- **Einzelprüfung:** `GET /expose/{id}` mit `User-Agent: ImmoScout_27.3_26.0_._`,
  `Accept: application/json`. Lebendes Inserat → 200 (JSON mit `header.id`),
  unbekanntes → 404. Laut Fredy heißt nur 404 „weg“; 429 (zu viele Anfragen)
  ist nie „weg“.
- Detailseite für den Nutzer: `https://www.immobilienscout24.de/expose/{id}`.
- Gespeicherte Antwort für Testdaten:
  `/private/tmp/claude-501/s/195661394399/scratchpad/is24/list.json`
  (100 Einträge, 2026-12-14).

## Design

### 1. Quelle `app/collector/sources/immoscout24.py`

- `NAME = "immoscout24"`, `INVENTORY_MODE = "partial"` (wie Kleinanzeigen),
  ID `immoscout24-<id>`.
- `fetch(search)`: genau ein `POST` (Parameter oben, `numberofrooms` aus
  `min_rooms`/`max_rooms` der Suche, sonst ohne Zimmerfilter), `timeout` 30 s,
  frisches `requests.post` (keine Sitzung), kein eigenes `Accept-Encoding`.
  Wirft nie.
- `parse(text, search) -> (listings, raw_count, page_ok)`:
  - kein JSON / kein Objekt / `resultListItems` fehlt oder keine Liste →
    `page_ok = False` (mit WARNING, die den Verdacht „App-Kennung abgelehnt“
    nennt, wenn die Antwort kein JSON war).
  - `raw_count` = Zahl der lesbaren `EXPOSE_RESULT`-Einträge.
  - Einträge vorhanden, aber keiner lesbar → `page_ok = False` + WARNING;
    einzelne unlesbare → WARNING mit Anzahl.
  - `resultListItems` leer (auch bei `totalResults` 0) → `page_ok = False` + WARNING;
    lesbare Einträge, aber keiner mit PLZ in `address.line` → `page_ok = False` + WARNING.
  - Danach Gebietsfilter `filters.area_match` (PLZ aus `address.line`, erste
    fünfstellige Zahl; Zimmer aus dem „Zi.“-Wert) und Stichwortfilter.
- Inserat: `title`, `price` = „1.303 € warm“ (Wert aus dem „€“-Attribut +
  „ warm“, weil `pricetype=calculatedtotalrent`), `location` = `address.line`,
  `description` = „4 Zimmer, 81 m² · privat“ bzw. „· gewerblich“ (fehlende
  Teile weglassen), `url` = Detailseite, `image` = `titlePicture.preview`
  oder `""`.
- `check_alive(listing) -> "alive" | "gone" | "unknown"`: ein `GET /expose/{id}`
  (ID aus `listing["id"]`), 200 mit JSON-Objekt → „alive“, 404 → „gone“,
  alles andere (429, 5xx, kein JSON, Netzwerkfehler) → „unknown“. Keine
  Wiederholung; die nächtliche Prüfung pausiert ohnehin 3 s zwischen den
  Inseraten und hat die Kontrollprobe (`presence.run_housekeeping`).

### 2. Filter und Konfiguration

- Suchfelder: `plz` (Standard: die gemeinsame Liste `DEFAULT_TARGET_PLZ`),
  `min_rooms` (Standard 3), `max_rooms`, `exclude_keywords` (Standard: die
  Kleinanzeigen-Liste `DEFAULT_EXCLUDE_KEYWORDS` **ohne „nachmiete“** –
  Zwischenmiete, befristet, möbliert … fliegen raus, Nachmieter-Inserate
  bleiben; Entscheidung des Nutzers 2026-12-14: auf ImmoScout24 ist
  „Nachmieter gesucht“ meist ein normaler unbefristeter Vertrag),
  `exclude_title_keywords` (Standard leer).
- `config.py`: `CONFIG_FILENAMES["immoscout24"] = "immoscout24_config.json"`,
  Standard-Suche „ImmoScout24 – Prenzlauer Berg und Umgebung“,
  `check_interval_seconds: 600`, Mindestwert 430 (430 × 0,7 Jitter ≥ 300 s) (über den vorhandenen
  Mechanismus `MIN_INTERVAL_BY_SOURCE`), `housekeeping_hour` wie
  Kleinanzeigen (Standard 2). `SOURCE_LABELS["immoscout24"] = "ImmoScout24"`.
- `sources/__init__.py`: registrieren.

### 3. Nächtliche Prüfung

- Läuft über die vorhandene Mechanik für Quellen im Modus `partial`
  (`runner._housekeeping` → `presence.run_housekeeping` mit
  `immoscout24.check_alive`), samt Kontrollprobe und Abschlussprüfung.
  Keine Änderung an `presence.py` nötig; prüfen, dass nichts darin auf
  „kleinanzeigen“ festgelegt ist.

### 4. Doku

- CLAUDE.md: Abschnitt zur Quelle (Schnittstelle, beide App-Kennungen, dass
  eine abgelehnte Kennung als 200 ohne JSON kommt und dann die Kennung
  aktualisiert werden muss – Fredy als Nachschlagequelle, Mindesttakt,
  nur 404 = weg).
- README: Quelle, Datei, Felder.

### 5. Tests

- Ohne Netz, mit der gespeicherten Antwort (gekürzt nach Ermessen).
- `parse`: Felder des ersten Eintrags exakt (ID, Preis „… € warm“, Ort,
  Beschreibung mit „privat“/„gewerblich“, URL, Bild); Gebiets- und
  Zimmerfilter; Standard-Ausschlüsse greifen (z. B. Titel mit „möbliert“),
  Titel „Nachmieter gesucht“ bleibt; Eintrag ohne PLZ in `address.line` wird
  vom PLZ-Filter verworfen, ist aber lesbar.
- Ausfälle: HTML/Text statt JSON → nicht ok; `resultListItems` fehlt → nicht
  ok; `totalResults` 5 mit leerer Liste → nicht ok; alle Einträge unlesbar →
  nicht ok; `totalResults` 0 und leere Liste → nicht ok (die Suche deckt ganz Berlin ab, rund 2000 Treffer; leer heißt Sperre oder Defekt, wie bei Kleinanzeigen); Einträge ohne jede PLZ → nicht ok.
- `fetch`: genau ein POST, URL-Parameter (Zimmer aus der Suche,
  `sorting=-firstactivation`, `pagesize=100`), App-Kennung, Rumpf, kein
  `Accept-Encoding`; HTTP 429/500 → Fehler mit Status; Netzwerkfehler wirft
  nicht.
- `check_alive`: 200 → alive, 404 → gone, 429/500/kein JSON/Netzwerkfehler →
  unknown; richtige URL und Kennung.
- Einbindung: Standard-Konfiguration gültig (Intervall 600, Mindestwert 430 (430 × 0,7 Jitter ≥ 300 s)
  wird durchgesetzt), Quelle erscheint in `/api/health` und auf der
  Konfigurationsseite.

## Festlegungen beim Gegenlesen (eigene Entscheidungen, 2026-12-14)

- **Lesbar** ist ein Eintrag mit `type == "EXPOSE_RESULT"`, `item` als Objekt
  und nicht-leerer `id`. Fehlender Titel → „–“; fehlende Adresse oder
  Attribute machen ihn nicht unlesbar (der PLZ-Filter verwirft ihn dann).
- Fehlt das „€“-Attribut, ist `price` leer (ohne „ warm“); das Inserat wird
  trotzdem gespeichert. Zimmer „3,5 Zi.“ und „3.5 Zi.“ werden beide gelesen;
  fehlt die Zimmerangabe, passt der Zimmerfilter (wie `area_match`).
- `published` wird nicht verwendet; Fundzeit ist wie bei allen Quellen die
  eigene des Sammlers.
- `check_alive`: auch 200 ohne JSON-Objekt → „unknown“.
- Die Fehlermeldung zum Mindesttakt wird allgemein formuliert (nicht mehr nur
  „Zugangsschlüssel“), damit sie für ImmoScout24 passt.

## Dem Bauenden überlassen

Signaturen im Detail, Log-Formulierungen, Kürzen der Testdaten, Aufteilung der
Tests.

## Offene Risiken

- Inoffizielle Schnittstelle: kann jederzeit wegfallen oder die App-Kennung
  ablehnen – dann meldet die Zustandsanzeige eine Störung, und die Kennung muss
  von Hand aktualisiert werden (Fredy ist die beste Quelle dafür).
- Sperre der IP-Adresse des Heimanschlusses für ImmoScout24.
- Die nächtliche Prüfung braucht eine Anfrage je gespeichertem Inserat; bei
  vielen gespeicherten Inseraten dauert sie entsprechend (3 s Pause je
  Inserat).
