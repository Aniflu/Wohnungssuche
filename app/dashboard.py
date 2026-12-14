#!/usr/bin/env python3
"""
Wohnungsmonitor – Flask Dashboard
Lauscht auf 0.0.0.0:5000 im Docker-Container. Dünne Schicht über dem SQLite-Store
des Collectors.
"""

import json
from datetime import datetime
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request

from collector import health
from collector.config import (CONFIG_FILENAMES, DATA_DIR, SOURCE_LABELS, ConfigCache,
                              settings, validate_config, write_config_atomic)
from collector.store import Store
from collector.watchdog import read_heartbeat

LOG_LINES = 200


def create_app(data_dir: Path) -> Flask:
    data_dir = Path(data_dir)
    app = Flask(__name__, template_folder="templates")
    # Das tojson-Filter von Jinja sortiert Schlüssel von sich aus; SOURCE_LABELS
    # soll aber die Anzeige-Reihenfolge behalten.
    app.jinja_env.policies["json.dumps_kwargs"] = {"sort_keys": False}
    db_path = data_dir / "wohnungsmonitor.db"
    configs = ConfigCache(data_dir)
    log_file = data_dir / "crawler.log"
    heartbeat_file = data_dir / "collector.heartbeat"

    def get_store() -> Store:
        """Ein Store je Anfrage: sqlite-Verbindungen dürfen nicht zwischen den
        Threads des Flask-Servers geteilt werden."""
        if "store" not in g:
            g.store = Store(db_path)
        return g.store

    @app.teardown_appcontext
    def close_store(_exc):
        store = g.pop("store", None)
        if store is not None:
            store.close()

    def config_path(source: str) -> Path:
        return data_dir / CONFIG_FILENAMES.get(source, CONFIG_FILENAMES["kleinanzeigen"])

    @app.route("/")
    def index():
        return render_template("index.html", source_labels=SOURCE_LABELS)

    @app.route("/api/listings")
    def api_listings():
        listings    = get_store().visible_listings()
        search_name = request.args.get("search")
        only_new    = request.args.get("new") == "1"
        query       = request.args.get("q", "").lower()

        if search_name:
            listings = [l for l in listings if l["search_name"] == search_name]
        if only_new:
            listings = [l for l in listings if l["is_new"]]
        if query:
            listings = [l for l in listings if query in " ".join(
                [l["title"], l["description"], l["location"]]).lower()]
        return jsonify(listings)

    @app.route("/api/stats")
    def api_stats():
        listings = get_store().visible_listings()
        return jsonify({
            "total":      len(listings),
            "new":        sum(1 for l in listings if l["is_new"]),
            "searches":   sorted({l["search_name"] for l in listings}),
            "last_found": listings[0]["found_at"] if listings else None,
        })

    @app.route("/api/mark_seen", methods=["POST"])
    def mark_seen():
        get_store().mark_all_seen(datetime.now())
        return jsonify({"ok": True})

    @app.route("/api/delete/<listing_id>", methods=["DELETE"])
    def delete_listing(listing_id):
        get_store().hide(listing_id, datetime.now())
        return jsonify({"ok": True})

    @app.route("/api/config", methods=["GET", "POST"])
    def api_config():
        source = request.args.get("source", "kleinanzeigen")
        path = config_path(source)
        if request.method == "GET":
            try:
                return jsonify(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return jsonify({})
        cfg = request.get_json(silent=True)
        error = validate_config(cfg, source)
        if error:
            return jsonify({"ok": False, "error": error}), 400
        write_config_atomic(path, cfg)
        return jsonify({"ok": True})

    @app.route("/api/log")
    def api_log():
        source = request.args.get("source")
        try:
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return jsonify([])
        if source:
            lines = [l for l in lines if f"[{source}]" in l]
        return jsonify(lines[-LOG_LINES:][::-1])

    @app.route("/api/health")
    def api_health():
        now = datetime.now()
        searches, per_source = {}, {}
        for source in CONFIG_FILENAMES:
            cfg, _ = configs.load(source)
            per_source[source] = settings(cfg, source)
            searches[source] = [s["name"] for s in per_source[source]["searches"]]
        collector = read_heartbeat(heartbeat_file, now)
        beat = (datetime.fromisoformat(collector["heartbeat_at"])
                if collector["heartbeat_at"] else None)
        report = health.report(get_store(), searches, now=now,
                               settings=per_source, heartbeat_at=beat)
        report["collector"] = collector
        return jsonify(report)

    return app


if __name__ == "__main__":
    create_app(DATA_DIR).run(host="0.0.0.0", port=5000, debug=False)
