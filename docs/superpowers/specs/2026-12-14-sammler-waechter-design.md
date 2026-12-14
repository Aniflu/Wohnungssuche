# Wächter, Bestandsabgleich-Störung, vererbter Zustand – Design (kurz)

## Warum

Drei Lücken aus der Abschlussprüfung der Quelle inberlinwohnen (2026-12-14),
vom Nutzer so freigegeben:

1. Bleibt der Sammler in einem Abruf hängen, stehen alle Quellen still und
   niemand merkt es: der Sammler verschickt die Alarme selbst, und das
   Dashboard zeigt Störungen nicht an.
2. Scheitert der tägliche volle Lauf von inberlinwohnen dauerhaft, öffnet sich
   keine Störung, weil die normalen Läufe dazwischen gelingen.
3. Eine ausgeblendete Wohnung kann wieder auftauchen: ausgeblendet, solange nur
   die Zeile der direkten Quelle existiert; das Portal meldet sie später; die
   direkte Zeile wird 30 Tage nach „weg“ gelöscht – damit ist `hidden_at` weg.

## Ziele

- Ein hängender Sammler heilt sich selbst: spätestens 30 Minuten ohne
  Herzschlag führen zum Neustart des Containers, ohne dass jemand hinsehen muss.
- Ein dauerhaft scheiternder voller Lauf wird zur sichtbaren Störung.
- „Ausgeblendet“ und „gesehen“ gehören zur Wohnung und überleben das Löschen
  einzelner Zeilen.

## Nicht-Ziele

- Push-Benachrichtigung, Anzeige von Störungen im Dashboard.
- Harte Zeitgrenze je Abruf (Abruf in eigenem Thread) – verworfen: hängende
  Threads sammeln sich an, der Runner müsste umgebaut werden.
- Nur melden statt neu starten – verworfen: ohne Anzeige sieht es niemand.

## Ansätze für Punkt 1

1. **Herzschlag + Selbstbeendigung des Sammlers – gewählt.** Ein Wächter-Thread
   im Sammler-Prozess beendet den Prozess, wenn der Haupt-Thread 30 Minuten
   keinen Herzschlag gesetzt hat. `docker-entrypoint.sh` beendet dann wie heute
   schon den Container, Docker startet ihn neu. Ganz in Python, also testbar;
   kein Umbau am Start-Skript. (Dem Nutzer als „Start-Skript prüft den
   Herzschlag“ beschrieben – gleiche Wirkung, aber die Prüfung sitzt im
   Sammler selbst.)
2. Prüfung im Start-Skript per Datei-Alter – gleiche Wirkung, aber
   Shell-Logik ohne Tests.
3. Nur melden / Thread je Abruf – siehe Nicht-Ziele.

## Design

### 1. Wächter (`app/collector/watchdog.py`)

- `Watchdog(heartbeat_file, max_age_seconds=1800, ...)`:
  - `beat()` – merkt sich den Zeitpunkt (monotone Uhr) und aktualisiert die
    Datei `DATA_DIR/collector.heartbeat` (Inhalt: ISO-Zeitstempel). Ein
    Schreibfehler wird geloggt, wirft aber nie.
  - `expired()` – wahr, wenn der letzte `beat()` länger als `max_age_seconds`
    her ist.
  - `start()` – startet einen Daemon-Thread, der alle 30 s `expired()` prüft.
    Bei Ablauf: eine `[ALARM]`-Zeile ins Log („Sammler ohne Herzschlag seit N
    Minuten – Prozess wird beendet, der Container startet neu“), Log leeren,
    Prozess mit Code 1 hart beenden (`os._exit`).
- Der Runner setzt den Herzschlag: zu Beginn jedes Takts, nach jeder Suche und
  bei jeder Pause innerhalb der nächtlichen Einzelprüfung. Der Runner kennt
  nur eine Funktion `heartbeat_fn` (Standard: nichts tun), nicht den Wächter.
- 30 Minuten, weil der längste legitime Schritt ohne Herzschlag ein voller
  Portal-Lauf mit 10-Minuten-Budget ist.
- `/api/health` bekommt zusätzlich den Schlüssel `collector`:
  `{"heartbeat_at": ISO oder null, "age_seconds": Zahl oder null,
  "alive": bool}` (gelesen aus der Datei; `alive` = Alter ≤ 1800 s). Die
  Einträge je Quelle bleiben unverändert.

### 2. Störung „Bestandsabgleich“

- `FetchResult` bekommt `notice: str | None = None` mit drei Bedeutungen:
  `None` = nichts zu melden (alle bestehenden Quellen), Text = Bestandsabgleich
  gestört, `""` = Bestandsabgleich ausdrücklich in Ordnung.
- inberlinwohnen zählt gescheiterte volle Läufe in Folge je Suche und merkt
  sich den letzten Fehlertext. Ab `FULL_FAILURES_BEFORE_NOTICE = 3` trägt jedes
  erfolgreiche Ergebnis einen Text („Voller Lauf 3-mal in Folge gescheitert,
  zuletzt: …“). Ein erfolgreicher voller Lauf setzt den Zähler zurück und
  liefert `""`.
- Der Runner reicht `notice` nur bei Ergebnis „ok“ weiter: Text öffnet eine
  Störung der Art `housekeeping` mit der Suche als Betreff, `""` schließt sie,
  `None` lässt sie unberührt. (Die Art `housekeeping` wird wiederverwendet,
  weil die Tabelle `problems` nur drei Arten zulässt und beide Fälle dasselbe
  bedeuten: der Abgleich „was ist weg“ ist gerade nicht verlässlich.)
- Wird eine Suche gelöscht oder umbenannt, schließt sich ihre Störung wie bei
  den Abruf-Störungen.

### 3. Zustand vererben

- Legt `upsert_listings` eine **neue** Zeile an, übernimmt sie `hidden_at` und
  `seen_at` von vorhandenen Zeilen mit demselben `match_key` (jeweils den
  spätesten Wert, falls mehrere). Bestehende Zeilen werden nicht verändert.

## Dem Bauenden überlassen

Signaturen im Detail, Log-Formulierungen, Aufteilung der Tests.
