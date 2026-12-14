import json
from datetime import datetime

import pytest

from collector.config import CONFIG_FILENAMES
from collector.store import Store
from conftest import listing
from dashboard import create_app

ALL = {"kleinanzeigen", "gewobag", "howoge", "inberlinwohnen", "vonovia",
       "deutschewohnen", "adler", "immoscout24"}
T0 = datetime(2026, 12, 14, 10, 0)
KEYS = {"id", "title", "price", "location", "description", "url", "image",
        "search_name", "source", "found_at", "is_new"}


def seed(tmp_path, items):
    """items: Liste (listing, found_at). Legt die Datenbank vor create_app an."""
    store = Store(tmp_path / "wohnungsmonitor.db")
    for item, when in items:
        store.upsert_listings([item], when)
    store.close()


@pytest.fixture
def client(tmp_path):
    return create_app(tmp_path).test_client()


def test_listings_shape_and_order(tmp_path):
    seed(tmp_path, [
        (listing("kleinanzeigen-1"), datetime(2026, 12, 14, 9, 0)),
        (listing("howoge-2", source="howoge"), datetime(2026, 12, 14, 11, 0)),
    ])
    data = create_app(tmp_path).test_client().get("/api/listings").get_json()
    assert [d["id"] for d in data] == ["howoge-2", "kleinanzeigen-1"]
    assert set(data[0]) == KEYS
    assert data[0]["found_at"] == "2026-12-14T11:00:00"
    assert data[0]["is_new"] is True


def test_hidden_and_gone_are_not_listed(tmp_path):
    seed(tmp_path, [(listing("kleinanzeigen-1"), T0), (listing("kleinanzeigen-2"), T0),
                    (listing("kleinanzeigen-3"), T0)])
    store = Store(tmp_path / "wohnungsmonitor.db")
    store.hide("kleinanzeigen-1", T0)
    store.mark_gone(["kleinanzeigen-2"], T0)
    store.close()
    data = create_app(tmp_path).test_client().get("/api/listings").get_json()
    assert [d["id"] for d in data] == ["kleinanzeigen-3"]


def test_filters_search_new_q(tmp_path):
    seed(tmp_path, [
        (listing("kleinanzeigen-1", search_name="A", title="Altbau"), T0),
        (listing("kleinanzeigen-2", search_name="B", description="Balkon"), T0),
        (listing("kleinanzeigen-3", search_name="B", location="Pankow"), T0),
    ])
    store = Store(tmp_path / "wohnungsmonitor.db")
    store._conn.execute("UPDATE listings SET seen_at='x' WHERE id='kleinanzeigen-3'")
    store.close()
    c = create_app(tmp_path).test_client()
    ids = lambda url: sorted(d["id"] for d in c.get(url).get_json())
    assert ids("/api/listings?search=B") == ["kleinanzeigen-2", "kleinanzeigen-3"]
    assert ids("/api/listings?new=1") == ["kleinanzeigen-1", "kleinanzeigen-2"]
    assert ids("/api/listings?q=BALKON") == ["kleinanzeigen-2"]
    assert ids("/api/listings?q=pankow") == ["kleinanzeigen-3"]
    assert ids("/api/listings?search=B&new=1&q=balkon") == ["kleinanzeigen-2"]


def test_delete_hides_and_listing_stays_away_after_refind(tmp_path):
    seed(tmp_path, [(listing("kleinanzeigen-1"), T0)])
    c = create_app(tmp_path).test_client()
    assert c.delete("/api/delete/kleinanzeigen-1").get_json() == {"ok": True}
    assert c.get("/api/listings").get_json() == []
    store = Store(tmp_path / "wohnungsmonitor.db")
    store.upsert_listings([listing("kleinanzeigen-1")], datetime(2026, 12, 15))
    store.close()
    assert c.get("/api/listings").get_json() == []
    assert c.delete("/api/delete/unbekannt").get_json() == {"ok": True}


def test_mark_seen(tmp_path):
    seed(tmp_path, [(listing("kleinanzeigen-1"), T0), (listing("gewobag-2", source="gewobag"), T0)])
    c = create_app(tmp_path).test_client()
    assert c.post("/api/mark_seen").get_json() == {"ok": True}
    assert [d["is_new"] for d in c.get("/api/listings").get_json()] == [False, False]
    assert c.get("/api/listings?new=1").get_json() == []


def test_stats_keys(tmp_path):
    seed(tmp_path, [
        (listing("kleinanzeigen-1", search_name="B"), datetime(2026, 12, 14, 9, 0)),
        (listing("kleinanzeigen-2", search_name="A"), datetime(2026, 12, 14, 12, 0)),
    ])
    c = create_app(tmp_path).test_client()
    assert c.get("/api/stats").get_json() == {
        "total": 2, "new": 2, "searches": ["A", "B"],
        "last_found": "2026-12-14T12:00:00"}
    c.post("/api/mark_seen")
    assert c.get("/api/stats").get_json()["new"] == 0


def test_stats_empty(client):
    assert client.get("/api/stats").get_json() == {
        "total": 0, "new": 0, "searches": [], "last_found": None}


def test_config_roundtrip_per_source(tmp_path, client):
    assert client.get("/api/config?source=gewobag").get_json() == {}
    for source in CONFIG_FILENAMES:
        cfg = {"searches": [{"name": f"Suche {source} ä"}]}
        assert client.post(f"/api/config?source={source}", json=cfg).get_json() == {"ok": True}
        assert client.get(f"/api/config?source={source}").get_json() == cfg
        assert json.loads((tmp_path / CONFIG_FILENAMES[source]).read_text(encoding="utf-8")) == cfg
    # unbekannte oder fehlende Quelle: kleinanzeigen
    assert client.get("/api/config?source=xyz").get_json() == client.get("/api/config").get_json()
    assert client.get("/api/config").get_json()["searches"][0]["name"] == "Suche kleinanzeigen ä"


def test_config_get_unparsable_file_returns_empty_object(tmp_path, client):
    (tmp_path / "config.json").write_text("{kaputt", encoding="utf-8")
    assert client.get("/api/config").get_json() == {}


@pytest.mark.parametrize("body", ["[]", "null", '{"searches": [{}]}', "kein json"])
def test_invalid_config_post_is_rejected_with_400_and_file_untouched(tmp_path, client, body):
    path = tmp_path / "config.json"
    path.write_text('{"searches": []}', encoding="utf-8")
    r = client.post("/api/config", data=body, content_type="application/json")
    assert r.status_code == 400
    data = r.get_json()
    assert data["ok"] is False and data["error"]
    assert path.read_text(encoding="utf-8") == '{"searches": []}'
    assert not list(tmp_path.glob("*.tmp"))


def test_log_filter_by_source(tmp_path, client):
    lines = ["2026 [howoge] [A] eins", "2026 [kleinanzeigen] [B] zwei",
             "2026 [howoge] [A] drei äö"]
    (tmp_path / "crawler.log").write_text("\n".join(lines), encoding="utf-8")
    assert client.get("/api/log?source=howoge").get_json() == [lines[2], lines[0]]
    assert client.get("/api/log?source=kleinanzeigen").get_json() == [lines[1]]
    assert client.get("/api/log").get_json() == lines[::-1]


def test_log_limited_to_last_200_and_missing_file(tmp_path, client):
    assert client.get("/api/log").get_json() == []
    (tmp_path / "crawler.log").write_text("\n".join(f"z{i}" for i in range(250)))
    data = client.get("/api/log").get_json()
    assert len(data) == 200 and data[0] == "z249" and data[-1] == "z50"


def test_health_lists_all_sources(tmp_path, client):
    (tmp_path / "gewobag_config.json").write_text(json.dumps({"searches": [
        {"name": "G1"}, {"name": "alt", "source": "gewobag"}]}))
    data = client.get("/api/health").get_json()
    assert set(data) == ALL | {"collector"}
    # Altlast-Filter gilt nur für kleinanzeigen: in gewobag_config.json bleibt "alt"
    assert [s["name"] for s in data["gewobag"]["searches"]] == ["G1", "alt"]
    for source in set(data) - {"collector"}:
        assert data[source]["healthy"] is True
        assert data[source]["searches"]


def test_health_reports_collector_heartbeat(tmp_path, client):
    (tmp_path / "collector.heartbeat").write_text(datetime.now().isoformat())
    data = client.get("/api/health").get_json()
    assert data["collector"]["alive"] is True
    assert 0 <= data["collector"]["age_seconds"] < 60
    assert "kleinanzeigen" in data


def test_health_without_heartbeat_file(client):
    data = client.get("/api/health").get_json()
    assert data["collector"] == {"heartbeat_at": None, "age_seconds": None,
                                 "alive": False}
    assert "howoge" in data


def test_index_has_inberlinwohnen_config_box(client):
    html = client.get("/").get_data(as_text=True)
    assert "config-json-inberlinwohnen" in html
    assert "saveConfig('inberlinwohnen')" in html


def test_routes_work_under_a_real_threaded_server(tmp_path):
    import threading
    import urllib.request
    from werkzeug.serving import make_server

    seed(tmp_path, [(listing("kleinanzeigen-1"), T0), (listing("gewobag-2", source="gewobag"), T0)])
    server = make_server("127.0.0.1", 0, create_app(tmp_path), threaded=True)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def call(path, method="GET"):
        req = urllib.request.Request(base + path, method=method)
        with urllib.request.urlopen(req, timeout=10) as r:
            assert r.status == 200
            return json.loads(r.read())

    try:
        assert call("/api/stats")["total"] == 2
        assert len(call("/api/listings")) == 2
        assert set(call("/api/health")) == ALL | {"collector"}
        assert call("/api/mark_seen", "POST") == {"ok": True}
        assert call("/api/stats")["new"] == 0
        assert call("/api/delete/kleinanzeigen-1", "DELETE") == {"ok": True}
        assert [d["id"] for d in call("/api/listings")] == ["gewobag-2"]
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_store_is_closed_after_each_request(tmp_path, monkeypatch):
    closed = []
    original = Store.close

    def counting_close(self):
        closed.append(self)
        original(self)

    monkeypatch.setattr(Store, "close", counting_close)
    c = create_app(tmp_path).test_client()
    c.get("/api/stats")
    c.get("/api/listings")
    c.get("/api/log")  # braucht keinen Store
    assert len(closed) == 2 and closed[0] is not closed[1]


def test_stats_count_flats_not_rows(tmp_path):
    direct = listing("howoge-1", source="howoge",
                     url="https://www.howoge.de/immobiliensuche/wohnungssuche/detail/1770-24031-134.html")
    portal = listing("inberlinwohnen-5", source="inberlinwohnen",
                     url="https://www.howoge.de/wohnungen-gewerbe/wohnungssuche/detail/1770-24031-134.html?t=ibw")
    seed(tmp_path, [(direct, T0), (portal, T0)])
    c = create_app(tmp_path).test_client()
    stats = c.get("/api/stats").get_json()
    assert stats["total"] == 1 and stats["new"] == 1
    assert len(c.get("/api/listings").get_json()) == 1


@pytest.mark.parametrize("source", sorted(ALL))
def test_index_has_config_box_for_every_source(client, source):
    html = client.get("/").get_data(as_text=True)
    el = "config-json" if source == "kleinanzeigen" else f"config-json-{source}"
    assert f'id="{el}"' in html
    assert f"saveConfig('{source}')" in html


def test_index_labels_new_sources(client):
    html = client.get("/").get_data(as_text=True)
    assert "Deutsche Wohnen" in html and "Vonovia" in html and "Adler" in html
    assert "ImmoScout24" in html


def test_index_source_labels_keep_display_order(client):
    html = client.get("/").get_data(as_text=True)
    line = next(l for l in html.splitlines() if l.startswith("const SOURCE_LABELS"))
    assert [html_key for html_key in ("kleinanzeigen", "gewobag", "howoge",
            "inberlinwohnen", "vonovia", "deutschewohnen", "adler", "immoscout24")
            if html_key in line] == sorted(
        ("kleinanzeigen", "gewobag", "howoge", "inberlinwohnen", "vonovia",
         "deutschewohnen", "adler", "immoscout24"), key=line.index)


def test_health_flags_idle_source_and_source_without_searches(tmp_path, client):
    old = datetime.now().replace(microsecond=0)
    (tmp_path / "collector.heartbeat").write_text(old.isoformat())
    (tmp_path / "adler_config.json").write_text(json.dumps({"searches": []}))
    store = Store(tmp_path / "wohnungsmonitor.db")
    store.record_run("howoge", "Berlin – 3 Zimmer", datetime(2020, 1, 1, 12), 100,
                     "ok", 200, 5, 0, 0, None)
    store.close()
    data = client.get("/api/health").get_json()
    assert data["adler"]["healthy"] is False
    assert data["adler"]["problems"][0]["detail"] == "Keine Suche konfiguriert"
    assert data["howoge"]["healthy"] is False
    assert data["howoge"]["problems"][0]["kind"] == "fetch"
    assert data["howoge"]["problems"][0]["detail"].startswith("Seit ")
    assert data["vonovia"]["healthy"] is True


def test_index_save_config_reports_each_failure_kind(client):
    html = client.get("/").get_data(as_text=True)
    start = html.index("async function saveConfig(")
    body = html[start:html.index("// ── Log", start)]
    assert "Ungültiges JSON: " in body
    assert "Speichern fehlgeschlagen: " in body
    assert "Nicht gespeichert: " in body
    assert body.index("Ungültiges JSON") < body.index("Speichern fehlgeschlagen") < body.index("Nicht gespeichert")
