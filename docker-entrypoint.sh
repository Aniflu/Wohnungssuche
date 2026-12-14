#!/bin/sh
# Startet Collector und Dashboard parallel im selben Container

echo "═══════════════════════════════════════"
echo "  Wohnungsmonitor starting..."
echo "═══════════════════════════════════════"

# Collector (alle vier Quellen) im Hintergrund starten
(cd /app/app && exec python -m collector) &
COLLECTOR_PID=$!

# Dashboard im Hintergrund starten
python /app/app/dashboard.py &
DASHBOARD_PID=$!

shutdown() {
    echo "Shutting down..."
    kill "$COLLECTOR_PID" "$DASHBOARD_PID" 2>/dev/null
    wait "$COLLECTOR_PID" "$DASHBOARD_PID" 2>/dev/null
    exit 0
}
trap shutdown TERM INT

# Solange laufen lassen, bis EINER der zwei Prozesse endet (auch bei Crash).
# Danach den Container mit Fehlercode beenden, damit "restart: unless-stopped"
# beide Prozesse sauber neu startet, statt den toten Prozess unbemerkt
# liegen zu lassen.
while kill -0 "$COLLECTOR_PID" 2>/dev/null && kill -0 "$DASHBOARD_PID" 2>/dev/null; do
    sleep 2
done

echo "Ein Prozess wurde beendet - Container wird gestoppt, damit ein Neustart erfolgen kann."
kill "$COLLECTOR_PID" "$DASHBOARD_PID" 2>/dev/null
wait "$COLLECTOR_PID" "$DASHBOARD_PID" 2>/dev/null
exit 1
