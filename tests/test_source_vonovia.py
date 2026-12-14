import copy
import json
from pathlib import Path

import pytest
import requests

from collector.sources import deutschewohnen, vonovia, vonovia_api
from conftest import FakeResponse, FakeSession

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def token_ok():
    return FakeResponse(json_data={"token": "abc"})


def page(data, status=200):
    return FakeResponse(status=status, text=json.dumps(data))


def install(monkeypatch, responses):
    fake = FakeSession(responses)
    monkeypatch.setattr(vonovia_api.requests, "Session", lambda: fake)
    return fake


def test_vonovia_fetch_gets_token_then_list(monkeypatch):
    fake = install(monkeypatch, [token_ok(), page(load("vonovia_list.json"))])
    r = vonovia.fetch({"name": "V", "plz": ["10965"], "min_rooms": 3})
    assert r.outcome == "ok" and r.raw_count == 19
    assert [l["id"] for l in r.listings] == ["vonovia-1439900031"]
    assert len(r.present_ids) == 19 and "vonovia-1439900031" in r.present_ids
    l = r.listings[0]
    assert l["source"] == "vonovia" and l["search_name"] == "V"
    assert l["price"] == "1.770 € kalt"
    assert l["location"] == "Eylauer Str. 15 a, 10965 Berlin OT Kreuzberg"
    assert l["description"] == "3 Zimmer, 71,83 m²"
    assert l["url"] == "https://www.vonovia.de/zuhause-finden/immobilien/charmante-3-zimmer-wohnung-mit-idealem-wohnkomfort-82-1439900031"
    token_url, _ = fake.calls[0]
    assert token_url == "https://www.vonovia.de/api/real-estate/search-token?dataSet=vonovia"
    list_url, kw = fake.calls[1]
    assert "locationDisplay=Berlin" in list_url and list_url.endswith("&limit=50&offset=0")
    assert kw["headers"]["x-von-search-token"] == "abc"
    assert "Accept-Encoding" not in kw["headers"]


def test_deutschewohnen_pages_until_count(monkeypatch):
    p1 = load("deutschewohnen_list.json")
    assert len(p1["results"]) == 50 and p1["paging"]["info"]["count"] == 81
    entries = []
    for i in range(31):
        e = copy.deepcopy(p1["results"][i])
        e["wrk_id"] = f"9{i:09d}"
        e["slug"] = f"kopie-{i}"
        entries.append(e)
    p2 = {"paging": {"info": {"count": 81, "limit": 50}}, "results": entries}
    fake = install(monkeypatch, [token_ok(), page(p1), page(p2)])
    r = deutschewohnen.fetch({"name": "D", "plz": ["10243", "10365"], "min_rooms": 3})
    assert r.outcome == "ok"
    assert r.raw_count == 81 and len(r.present_ids) == 81
    assert {"deutschewohnen-1649520009", "deutschewohnen-1649550001",
            "deutschewohnen-1643670003"} <= {l["id"] for l in r.listings}
    assert fake.calls[2][0].endswith("&offset=50")
    assert "dataSet=deuwo" in fake.calls[1][0]
    assert len(fake.calls) == 3


def test_token_without_token_field_fails_without_list_call(monkeypatch):
    fake = install(monkeypatch, [FakeResponse(json_data={})])
    r = vonovia.fetch({"name": "V"})
    assert r.outcome == "error" and "Zugangsschlüssel" in r.error
    assert len(fake.calls) == 1


def test_token_not_json_fails(monkeypatch):
    fake = install(monkeypatch, [FakeResponse(text="<html>Fehler</html>")])
    r = vonovia.fetch({"name": "V"})
    assert r.outcome == "error" and "Zugangsschlüssel" in r.error
    assert len(fake.calls) == 1


def test_token_http_error_has_status(monkeypatch):
    install(monkeypatch, [FakeResponse(status=500)])
    r = vonovia.fetch({"name": "V"})
    assert r.error == "Zugangsschlüssel: HTTP 500" and r.http_status == 500


def test_list_406_fails_with_status(monkeypatch):
    install(monkeypatch, [token_ok(), FakeResponse(status=406)])
    r = vonovia.fetch({"name": "V"})
    assert r.outcome == "error" and r.http_status == 406
    assert "Liste Seite 1" in r.error


def test_network_error_never_raises(monkeypatch):
    install(monkeypatch, [token_ok(), requests.ConnectionError("weg")])
    r = vonovia.fetch({"name": "V"})
    assert r.outcome == "error" and "Liste Seite 1: ConnectionError: weg" == r.error


def test_more_than_max_pages_is_not_ok(monkeypatch):
    full = {"paging": {"info": {"count": 10_000}},
            "results": load("deutschewohnen_list.json")["results"]}
    fake = install(monkeypatch, [token_ok()] + [page(full) for _ in range(vonovia_api.MAX_PAGES + 1)])
    r = deutschewohnen.fetch({"name": "D"})
    assert r.outcome != "ok"
    assert len(fake.calls) == 1 + vonovia_api.MAX_PAGES


def test_non_rental_entries_are_skipped():
    entries = load("vonovia_list.json")["results"][:2]
    entries[1] = {**entries[1], "vermarktungsart_miete": "0"}
    listings, present, raw_count, unreadable = vonovia_api.parse_entries(entries, vonovia.BRAND, {"name": "t"})
    assert raw_count == 1 and len(present) == 1 and unreadable == 0


def test_all_entries_unreadable_is_not_page_ok(caplog):
    text = json.dumps({"results": [{"titel": "x"}, {"titel": "y"}]})
    with caplog.at_level("WARNING"):
        listings, raw_count, ok = vonovia.parse(text, {"name": "t"})
    assert ok is False and listings == [] and raw_count == 0
    assert any(r.levelname == "WARNING" and "2" in r.getMessage() for r in caplog.records)


def test_empty_results_is_ok():
    assert vonovia.parse('{"results": [], "paging": {"info": {"count": 0}}}', {"name": "t"}) == ([], 0, True)


def test_results_missing_is_not_ok():
    assert vonovia.parse('{"error": "x"}', {"name": "t"})[2] is False
    assert vonovia.parse("<html>", {"name": "t"})[2] is False


def test_exclude_keywords_apply():
    text = json.dumps(load("deutschewohnen_list.json"))
    s = {"name": "t", "plz": ["10365"], "exclude_keywords": ["nachmieter"]}
    ids = {l["id"] for l in deutschewohnen.parse(text, s)[0]}
    assert "deutschewohnen-1643670003" not in ids
    ids = {l["id"] for l in deutschewohnen.parse(text, {"name": "t", "plz": ["10365"]})[0]}
    assert "deutschewohnen-1643670003" in ids


def _full_page(count, n=50):
    entries = load("deutschewohnen_list.json")["results"][:n]
    data = {"results": entries}
    if count is not None:
        data["paging"] = {"info": {"count": count}}
    return data


def test_server_caps_page_size_is_suspect(monkeypatch, caplog):
    install(monkeypatch, [token_ok(), page(_full_page(81, 20))])
    with caplog.at_level("WARNING"):
        r = deutschewohnen.fetch({"name": "D"})
    assert r.outcome == "suspect"
    assert any("20" in m.getMessage() and "81" in m.getMessage() for m in caplog.records)


def test_full_page_without_count_is_suspect(monkeypatch):
    install(monkeypatch, [token_ok(), page(_full_page(None))])
    assert deutschewohnen.fetch({"name": "D"}).outcome == "suspect"


def test_empty_results_with_count_is_suspect(monkeypatch):
    install(monkeypatch, [token_ok(), page({"results": [], "paging": {"info": {"count": 81}}})])
    assert deutschewohnen.fetch({"name": "D"}).outcome == "suspect"


def test_empty_results_with_count_zero_is_ok(monkeypatch):
    install(monkeypatch, [token_ok(), page({"results": [], "paging": {"info": {"count": 0}}})])
    assert deutschewohnen.fetch({"name": "D"}).outcome == "ok"


def test_count_missing_on_second_page_is_suspect(monkeypatch):
    install(monkeypatch, [token_ok(), page(_full_page(81)), page(_full_page(None, 31))])
    assert deutschewohnen.fetch({"name": "D"}).outcome == "suspect"


def test_page_without_any_rental_is_not_ok(caplog):
    entries = load("vonovia_list.json")["results"][:3]
    entries = [{**e, "vermarktungsart_miete": "0"} for e in entries]
    text = json.dumps({"results": entries, "paging": {"info": {"count": 3}}})
    with caplog.at_level("WARNING"):
        assert vonovia.parse(text, {"name": "t"})[2] is False
    assert any(r.levelname == "WARNING" for r in caplog.records)


def test_rental_flag_as_int_is_accepted():
    entries = load("vonovia_list.json")["results"][:2]
    entries = [{**e, "vermarktungsart_miete": 1} for e in entries]
    _l, present, raw_count, unreadable = vonovia_api.parse_entries(entries, vonovia.BRAND, {"name": "t"})
    assert len(present) == 2 and unreadable == 0


def test_unreadable_rental_with_known_id_stays_present(caplog):
    entries = load("vonovia_list.json")["results"][:2]
    entries[1] = {**entries[1], "preis": "auf Anfrage"}
    entries.append({k: v for k, v in entries[0].items() if k != "slug"} | {"wrk_id": "777"})
    with caplog.at_level("WARNING"):
        listings, present, raw_count, unreadable = vonovia_api.parse_entries(
            entries, vonovia.BRAND, {"name": "t"})
    assert unreadable == 2 and raw_count == 1
    assert present == {f"vonovia-{e['wrk_id']}" for e in entries}


def test_null_address_parts_do_not_become_none_text():
    entry = {**load("vonovia_list.json")["results"][0], "strasse": None, "plz": None, "ort": None}
    l = vonovia_api._to_listing(entry, vonovia.BRAND, {"name": "V"})
    assert "None" not in l["location"]
    entry["strasse"], entry["plz"], entry["ort"] = "Weg 1", "10965", None
    l = vonovia_api._to_listing(entry, vonovia.BRAND, {"name": "V"})
    assert l["location"] == "Weg 1, 10965" and "None" not in l["location"]
