# Quelle inberlinwohnen.de – Design

## Kontext und Warum

Der Sammler deckt heute kleinanzeigen.de, Gewobag und HOWOGE ab. Von den
landeseigenen Wohnungsunternehmen fehlen damit degewo, GESOBAU, STADT UND LAND,
WBM und berlinovo. Deren freie Wohnungen stehen gebündelt im „Wohnungsfinder“
auf `https://www.inberlinwohnen.de/wohnungsfinder/` – eine Quelle bringt also
vier bis fünf neue Vermieter.

Das Portal enthält auch Gewobag- und HOWOGE-Wohnungen. Entscheidung des Nutzers
(2026-12-14): **beide Wege behalten und beim Anzeigen zusammenfassen** – das
Portal ist dann zugleich ein Netz, falls eine der direkten Quellen ausfällt.

## Ziele

- inberlinwohnen.de läuft als vierte Quelle im bestehenden Sammler, mit
  derselben Störungserkennung, demselben Zeitplan und derselben Config-Prüfung
  wie die anderen.
- Eine Wohnung, die über zwei Quellen ankommt, erscheint im Dashboard genau
  einmal. Fällt eine der beiden Quellen aus, bleibt sie sichtbar.
- „Gesehen“ und „Ausblenden“ gelten für die Wohnung, nicht für eine der beiden
  Zeilen: eine ausgeblendete oder gesehene Wohnung taucht nicht wieder als
  „NEU“ auf, nur weil die zweite Quelle sie später auch meldet.
- Eine kaputte oder veränderte Portalseite wird als Störung gemeldet, nie als
  „keine neuen Inserate“.

## Nicht-Ziele

- ImmoScout24, Immowelt, Vonovia und weitere Quellen (eigene Folgeprojekte).
- Beschreibungstexte von den Detailseiten der Vermieter nachladen.
- Server-seitige Filter des Portals (Livewire-Aufrufe) nutzen – gefiltert wird
  lokal.
- Push-Benachrichtigung, Umbau der Oberfläche.

## Anti-Ziele

- Quellen dürfen sich nicht gegenseitig Wohnungen als verschwunden markieren.
  Die Verschwunden-Logik bleibt strikt je Quelle.
- Kein Abruf aller ~55 Seiten in jedem 5-Minuten-Zyklus (~35 MB).

## Was über das Portal bekannt ist (geprüft 2026-12-14)

- Einfacher `GET` ohne Browser liefert HTTP 200, kein Bot-Schutz beobachtet.
  Eine Seite ist ~630 KB groß.
- Die Seite ist eine Livewire-Anwendung. Die Daten stehen als JSON im
  HTML-Attribut `wire:snapshot` (HTML-escaped). Livewire verpackt Listen und
  Objekte als Paar `[wert, {"s": …}]`; das muss rekursiv ausgepackt werden.
- Zwei Arten von Snapshots sind relevant:
  - **Wohnungs-Snapshot:** `data.item` mit u. a. `id` (Zahl, fortlaufend),
    `objectId`, `title`, `deeplink` (Link zur Anzeige beim Vermieter),
    `rooms` und `area` (Text mit Komma, z. B. `"2,5"`), `rentNet`,
    `extraCosts` (Text, deutsches Format `"1.221,97"`), `rentGross` (Zahl,
    Gesamtmiete), `address` (`street`, `number`, `zipCode`, `district` =
    ganzer Bezirk, z. B. `"Pankow"`), `company.name` (mit Leerzeichen am Ende,
    z. B. `"Gewobag "`), `imagePath`, `occupationDate`, `createdAt`,
    `details` (verschachtelte Liste aus `{label, value}`; Label `"WBS"` hat
    die Werte `"erforderlich"` / `"nicht erforderlich"`).
  - **Listen-Snapshot:** `data.itemIds` = die IDs **aller** aktuell
    angebotenen Wohnungen (547 Stück, aufsteigend), dazu `data.itemsPerPage`
    (10). Er steht auf jeder Seite.
- Blättern über `?page=N`, sortiert nach Einstelldatum absteigend (neueste
  zuerst). Seite 1 und 2 lieferten 20 verschiedene Wohnungen.
- Etwa fünf neue Wohnungen pro Tag im ganzen Portal.
- Datenfehler kommen vor (`occupationDate` `"01.02.0026"`, vertauschte
  Koordinaten). Solche Felder werden nur als Text durchgereicht.
- Abgleich mit den direkten Quellen: Der `deeplink` unterscheidet sich vom
  Link der direkten Quelle (HOWOGE: anderer Pfad und `?t=ibw`; Gewobag:
  fehlender Schrägstrich am Ende), aber **Vermieter-Domain plus letztes
  Pfadsegment ohne `.html`** ist identisch. Belegt an echten Daten:
  `howoge.de` + `1770-24031-134`, `gewobag.de` + `1000-00186-0101-0140`.

## Ansätze

**Für die Doppelten** (vom Nutzer entschieden):

1. Portal überspringt Gewobag/HOWOGE – einfach, aber kein Netz.
2. **Beide speichern, beim Anzeigen zusammenfassen – gewählt.** Quellen bleiben
   unabhängig, das Netz ergibt sich von selbst. Kosten: doppelte Zeilen, und
   jede spätere Auswertung (Push) muss denselben Schlüssel beachten.
3. Beim Speichern auf eine Zeile abgleichen – schlanke Datenbank, greift aber
   in die Verschwunden-Logik ein („wem gehört die Zeile, wenn eine Quelle
   ausfällt?“). Verworfen.
4. Portal vergibt Gewobag-/HOWOGE-IDs – verworfen, die Quellen würden sich
   gegenseitig Wohnungen als verschwunden markieren.

**Für den Abruf** (meine Entscheidung):

1. Jeden Zyklus alle Seiten – zu viel Last.
2. **Jeden Zyklus die neuesten Seiten, einmal täglich alle; „weg“ über die
   ID-Liste – gewählt.**
3. Nur neueste Seiten, „weg“ per nächtlicher Einzelprüfung der Vermieter-Links
   (wie Kleinanzeigen) – unnötig, weil die ID-Liste den Bestand schon nennt,
   und es würde fünf fremde Seiten mit je eigenem „weg“-Signal abfragen.

## Design

### 1. Quellen-Modul `app/collector/sources/inberlinwohnen.py`

- `NAME = "inberlinwohnen"`, `INVENTORY_MODE = "complete"`.
- Listing-ID: `inberlinwohnen-<item.id>`.
- `parse(text, search)` liest eine Seite und liefert zusätzlich zur üblichen
  Dreiergruppe die ID-Liste und die Seitengröße (genaue Signatur ist Sache des
  Bauenden; die drei bestehenden Quellen behalten ihre).
- `page_ok` einer Seite heißt: Listen-Snapshot mit `itemIds` und
  `itemsPerPage` gefunden **und** die Seite enthält so viele
  Wohnungs-Snapshots wie erwartet
  (`min(itemsPerPage, len(itemIds) − (page−1)·itemsPerPage)`). Ein leerer
  Bestand (`itemIds == []`) ist ok.
- `fetch(search)`:
  - Normaler Lauf: Seiten 1 bis `PAGES_PER_CYCLE = 2`.
  - Voller Lauf: alle Seiten laut `itemIds`/`itemsPerPage` der ersten Seite,
    mit Sicherheitsgrenze `MAX_PAGES = 150` (darüber: Fehler).
  - Ein voller Lauf ist fällig, wenn für genau diese Suche (Inhalt des
    Such-Objekts) heute noch keiner **erfolgreich** war. Das wird im
    Arbeitsspeicher des Moduls gemerkt – also voller Lauf nach jedem
    Prozessstart, nach jeder Änderung der Suche und einmal pro Kalendertag.
    Das füllt Lücken nach Ausfällen und holt nach einer Filteränderung den
    Altbestand nach.
  - Zwischen zwei Seitenabrufen 1–2 s Pause. Jeder Abruf mit frischem
    `requests.get()` (keine Session), Timeout 30 s.
  - Ist irgendeine Seite nicht ok oder nicht HTTP 200, ist das ganze Ergebnis
    nicht ok (kein Teil-Ergebnis, keine „weg“-Wertung, voller Lauf gilt als
    nicht erledigt). Wirft nie.
  - **Rückzug nach einem gescheiterten vollen Lauf** (meine Festlegung): der
    nächste volle Versuch frühestens nach `FULL_RETRY_SECONDS = 3600`; bis
    dahin laufen normale 2-Seiten-Läufe. So wird ein Dauerfehler auf einer
    hinteren Seite nicht zu 55 Abrufen alle fünf Minuten.
  - `raw_count` = Anzahl gelesener Wohnungen vor den Filtern.
  - `present_ids` (siehe 2.), mit Präfix (meine Festlegung, damit ein
    **verengter Filter** wie bei HOWOGE/Gewobag wirkt und alte Treffer
    verschwinden):
    - Das Modul merkt sich je Suche die Menge `M` der IDs, die beim letzten
      erfolgreichen vollen Lauf die Filter bestanden haben (im
      Arbeitsspeicher, zusammen mit dem Voll-Lauf-Vermerk).
    - Gibt es `M` für diese Suche: `present_ids` = (`M` ∪ Treffer dieses
      Laufs) ∩ `itemIds` der ersten Seite.
    - Gibt es `M` noch nicht (voller Lauf steht aus oder ist gescheitert):
      `present_ids` = alle `itemIds` – im Zweifel behalten.
- **Mehrere Suchen** (meine Festlegung): erwartet wird eine Suche; Bezirke
  und Zimmerbereich decken das Übliche ab. Mehrere Suchen funktionieren,
  laden die Seiten aber je Suche erneut (kein Seiten-Zwischenspeicher). Das
  steht so in der README.
- **Unlesbare Wohnung** (meine Festlegung): Ein Wohnungs-Snapshot ohne
  `id` oder `deeplink` wird mit WARNING im Log übersprungen und zählt für
  die Vollständigkeitsprüfung der Seite trotzdem mit – ein einzelner
  kaputter Eintrag legt die Quelle also nicht lahm. Enthält eine Seite aber
  Snapshots und **keiner** ist lesbar, ist die Seite nicht ok (dann hat sich
  die Struktur geändert).

**Filter (lokal, je Suche):**

| Feld | Bedeutung | Fehlt |
|---|---|---|
| `bezirke` | Liste ganzer Bezirke, Vergleich ohne Groß/Klein gegen `address.district` | alle Bezirke |
| `zimmer_von`, `zimmer_bis` | Bereich für `rooms` | offen |
| `wbs` | `"nein"` = nur „nicht erforderlich“, `"ja"` = nur „erforderlich“ | beides |
| `gesamtmiete_bis` | Obergrenze für `rentGross` | offen |
| `exclude_keywords` | Teilwort in Titel, über `filters.py` wie bei den anderen | `[]` |

Lässt sich bei einer Wohnung ein gefiltertes Feld nicht lesen (z. B. `rooms`
kein Zahlentext), wird sie **behalten** – lieber eine zu viel als eine
verpasst.

**Abbildung auf die Inserat-Felder:**

- `title`: `title`
- `price`: Gesamtmiete, z. B. `"699,45 € warm"`; ohne `rentGross` die
  Kaltmiete mit `"kalt"`.
- `location`: `"<Bezirk> – <Straße> <Nr>, <PLZ>"`
- `description`: eine Zeile aus Anbieter, Zimmer, Fläche, Kaltmiete,
  Nebenkosten, WBS, Bezug ab (was vorhanden ist).
- `url`: `deeplink` unverändert.
- `image`: `https://www.inberlinwohnen.de/img/<imagePath>`, sofern
  `imagePath` vorhanden. Die Bild-Adresse stammt aus Fredys Code und ist
  **nicht selbst geprüft** – der Bauende prüft sie mit einem Abruf und lässt
  das Bild leer, falls sie nicht stimmt.
- `search_name`: Name der Suche.

**Standard-Config** `data/inberlinwohnen_config.json`:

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

### 2. Erweiterung der gemeinsamen Schnittstelle

- `FetchResult` bekommt ein optionales Feld `present_ids: set[str] | None`
  (Standard `None`).
- `presence.apply_complete_cycle` nimmt als „vorhanden“ je Ergebnis
  `present_ids`, wenn gesetzt, sonst wie bisher die IDs der gelieferten
  Inserate. Alles andere (nur werten, wenn jede Suche ok war; zwei verpasste
  Läufe bis „weg“) bleibt.
- HOWOGE, Gewobag und Kleinanzeigen ändern sich nicht.

### 3. Abgleich-Schlüssel im Store

- Neue Spalte `listings.match_key TEXT NOT NULL DEFAULT ''` mit Index.
- Eine reine Funktion `match_key(listing_id, url) -> str` (eigenes kleines
  Modul im Collector):
  - Domain (ohne `www.`) ist `gewobag.de` oder `howoge.de` **und** der Pfad hat
    ein letztes Segment: `"<domain>/<letztes Segment ohne .html, klein>"`.
  - Sonst: die Listing-ID selbst (also eindeutig, keine Zusammenfassung).
  Die Beschränkung auf die zwei Domains ist Absicht: GESOBAU-Links haben gar
  kein Pfadsegment (`/?immo_ref=…`), eine allgemeine Regel würde alle
  GESOBAU-Wohnungen zu einer zusammenfassen.
- `upsert_listings` und `import_listing` setzen `match_key` bei jedem
  Schreiben.
- Bestehende Datenbanken: beim Öffnen des Stores wird die Spalte ergänzt,
  falls sie fehlt, und für Zeilen mit leerem `match_key` nachgetragen.

### 4. Zusammenfassen beim Anzeigen

`visible_listings()` fasst Zeilen mit gleichem `match_key` zu einer Wohnung
zusammen:

- Sichtbar, wenn **mindestens eine** Zeile der Gruppe `active` ist und
  **keine** Zeile der Gruppe ausgeblendet ist.
- Angezeigt wird eine aktive Zeile: bevorzugt die, deren Quelle nicht
  `inberlinwohnen` ist, sonst die mit dem ältesten `first_seen_at`.
- `found_at` = ältestes `first_seen_at` der Gruppe.
- `is_new` nur, wenn **keine** Zeile der Gruppe ein `seen_at` hat.
- `hide(id)` blendet alle Zeilen mit demselben `match_key` aus.
- Die Antwortfelder von `/api/listings` und `/api/stats` bleiben gleich;
  Zahlen zählen Wohnungen, nicht Zeilen.

### 5. Einbindung

- `sources/__init__.py`: Quelle registrieren.
- `config.py`: `CONFIG_FILENAMES` und `DEFAULT_CONFIGS` ergänzen. Damit kommen
  Config-Prüfung, `/api/config?source=inberlinwohnen`,
  `/api/log?source=inberlinwohnen` und `/api/health` von selbst mit.
- `index.html`: vierter Config-Kasten „inberlinwohnen“ und Eintrag in
  `SOURCE_LABELS`, nach dem Muster der bestehenden drei. Sonst keine
  Änderung an der Oberfläche.
- README und CLAUDE.md: Quelle, Config-Felder und die Zusammenfassen-Regel
  dokumentieren.

### 6. Tests

- Beispielseiten als Fixtures (eine volle Seite, die letzte/kürzere Seite,
  eine Seite ohne Livewire-Daten). Die Fixtures dürfen gekürzt werden, müssen
  aber echte Snapshots enthalten.
- Parser: Auspacken, Felder, Filter (inkl. „unlesbares Feld → behalten“),
  `page_ok`-Fälle.
- `fetch` mit gestelltem HTTP: normaler Lauf (2 Seiten), voller Lauf, voller
  Lauf nur einmal pro Tag/Suche, Fehler auf Seite N → Ergebnis nicht ok,
  nächster voller Versuch erst nach einer Stunde, dazwischen normale Läufe.
- `present_ids`: ohne `M` alle `itemIds`; mit `M` nur Treffer; nach
  verengtem Filter (neuer voller Lauf) fallen alte Treffer heraus.
- Unlesbare Wohnung wird übersprungen, Seite bleibt ok; Seite mit nur
  unlesbaren Wohnungen ist nicht ok.
- Presence: `present_ids` schützt eine gespeicherte Wohnung, die nicht auf den
  abgerufenen Seiten steht; eine ID, die aus `itemIds` verschwindet, ist nach
  zwei Läufen weg.
- `match_key`: beide belegten Paare, GESOBAU-Link, Kleinanzeigen-Link.
- Store: Nachrüsten der Spalte auf einer alten Datenbank; Zusammenfassen
  (Vorrang direkte Quelle, Netz-Fall „direkte Zeile weg, Portal aktiv“,
  `is_new`, `hide` über die Gruppe).

## Dem Bauenden überlassen

- Genaue Funktions-Signaturen und Aufteilung im Modul.
- User-Agent/Header (an den anderen Quellen orientieren).
- Formatierung der Zahlen in `price`/`description`.
- Reihenfolge der Schritte; sinnvoll ist: Schlüssel + Store, dann
  Schnittstelle, dann Quelle, dann Einbindung.

## Offene Risiken

- Ob das Portal wirklich jede Wohnung der Einzelseiten enthält und wie viel
  später als dort, ist ungeprüft. Nach einigen Tagen Betrieb lässt sich das an
  den doppelt gemeldeten Gewobag-/HOWOGE-Wohnungen ablesen (`first_seen_at`
  beider Zeilen).
- Das Portal kann seine Livewire-Struktur ändern; dann meldet die Quelle eine
  Störung (Seite nicht ok), statt still leer zu laufen.
- WBM und berlinovo waren in den 20 geprüften Wohnungen nicht dabei; ob ihre
  Links ein brauchbares Muster haben, spielt für den Abgleich keine Rolle
  (keine direkte Quelle vorhanden).
