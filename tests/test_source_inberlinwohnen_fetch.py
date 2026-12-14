from datetime import datetime, timedelta
import pytest
from conftest import FakeResponse
from collector.sources import inberlinwohnen as ibw
from test_source_inberlinwohnen import item, page

T0 = datetime(2026, 12, 14, 12, 0)
S = {"name": "L", "zimmer_von": 3}

class Portal:
    """Gestelltes Portal: Bestand = Liste von Wohnungen, neueste zuerst."""
    def __init__(self, items, per_page=10):
        self.items, self.per_page, self.calls, self.fail = items, per_page, [], {}
    def get(self, url, params=None, **kw):
        n = params["page"]; self.calls.append(n)
        assert kw["timeout"] == (10, 30) and url == ibw.URL
        if n in self.fail:
            return self.fail[n]
        chunk = self.items[(n - 1) * self.per_page: n * self.per_page]
        return FakeResponse(text=page(sorted(i["id"] for i in self.items), chunk, self.per_page))

@pytest.fixture
def env(monkeypatch):
    ibw.reset_state()
    clock = {"now": T0, "slept": []}
    monkeypatch.setattr(ibw, "_now", lambda: clock["now"])
    monkeypatch.setattr(ibw, "_sleep", clock["slept"].append)
    def portal(items, **kw):
        p = Portal(items, **kw); monkeypatch.setattr(ibw.requests, "get", p.get); return p
    clock["portal"] = portal
    return clock

def stock(n, **over):          # n Wohnungen, IDs n..1 (neueste zuerst), alle 3 Zimmer
    return [item(i, **over) for i in range(n, 0, -1)]
def P(*ns): return {f"inberlinwohnen-{n}" for n in ns}


def test_first_fetch_is_a_full_run_then_two_pages(env):
    p = env["portal"](stock(35))
    r = ibw.fetch(S)
    assert p.calls == [1, 2, 3, 4] and r.outcome == "ok" and r.raw_count == 35 and len(r.listings) == 35
    assert all(1 <= s <= 2 for s in env["slept"]) and len(env["slept"]) == 3
    p.calls.clear()
    r = ibw.fetch(S)
    assert p.calls == [1, 2] and r.outcome == "ok" and r.raw_count == 20

def test_full_run_again_on_next_day_and_on_changed_search(env):
    p = env["portal"](stock(35)); ibw.fetch(S); p.calls.clear()
    ibw.fetch({**S, "zimmer_von": 2}); assert p.calls == [1, 2, 3, 4]      # Suche geändert
    p.calls.clear(); env["now"] = T0 + timedelta(days=1)
    ibw.fetch(S); assert p.calls == [1, 2, 3, 4]                            # neuer Tag

def test_stock_smaller_than_two_pages(env):
    p = env["portal"](stock(7)); r = ibw.fetch(S)
    assert p.calls == [1] and r.outcome == "ok" and r.raw_count == 7
    p.calls.clear(); ibw.fetch(S); assert p.calls == [1]

def test_empty_stock_is_ok(env):
    env["portal"]([]); r = ibw.fetch(S)
    assert r.outcome == "ok" and r.listings == [] and r.present_ids == set()

def test_present_ids_before_and_after_a_full_run(env):
    items = stock(30); items[25] = item(5, rooms="1,0")                    # ID 5 passt nicht zum Filter
    p = env["portal"](items); p.fail[3] = FakeResponse(status=503)
    assert ibw.fetch(S).outcome == "error"                                 # voller Lauf scheitert
    r = ibw.fetch(S)                                                       # normaler Lauf, noch kein M
    assert p.calls[-2:] == [1, 2] and r.present_ids == P(*range(1, 31))    # im Zweifel alle
    p.fail.clear(); env["now"] = T0 + timedelta(seconds=ibw.FULL_RETRY_SECONDS)
    r = ibw.fetch(S)                                                       # voller Lauf gelingt
    assert r.present_ids == P(*range(1, 31)) - P(5)
    p.items = [i for i in p.items if i["id"] != 12]                        # 12 verschwindet (Seite 2 von 3)
    r = ibw.fetch(S)
    assert "inberlinwohnen-12" not in r.present_ids and "inberlinwohnen-3" in r.present_ids

def test_new_matching_flat_enters_present_ids_on_a_normal_run(env):
    p = env["portal"](stock(30)); ibw.fetch(S)
    p.items.insert(0, item(31)); r = ibw.fetch(S)
    assert p.calls[-2:] == [1, 2] and "inberlinwohnen-31" in r.present_ids
    r = ibw.fetch(S); assert "inberlinwohnen-31" in r.present_ids          # bleibt gemerkt

def test_narrowed_filter_drops_old_matches(env):
    env["portal"](stock(30))
    assert len(ibw.fetch(S).present_ids) == 30
    assert ibw.fetch({**S, "bezirke": ["Mitte"]}).present_ids == set()      # alle Wohnungen liegen in Pankow

def test_failed_full_run_backs_off_for_an_hour(env):
    p = env["portal"](stock(35)); p.fail[4] = FakeResponse(status=500)
    r = ibw.fetch(S)
    assert r.outcome == "error" and r.http_status == 500 and r.listings == [] and r.present_ids is None
    p.calls.clear(); env["now"] = T0 + timedelta(minutes=5)
    assert ibw.fetch(S).outcome == "ok" and p.calls == [1, 2]              # normaler Lauf dazwischen
    p.calls.clear(); env["now"] = T0 + timedelta(seconds=ibw.FULL_RETRY_SECONDS - 1)
    ibw.fetch(S); assert p.calls == [1, 2]
    p.calls.clear(); p.fail.clear(); env["now"] = T0 + timedelta(seconds=ibw.FULL_RETRY_SECONDS)
    ibw.fetch(S); assert p.calls == [1, 2, 3, 4]
    p.calls.clear(); ibw.fetch(S); assert p.calls == [1, 2]                # erledigt für heute

def test_page_without_livewire_data_is_suspect_and_gives_no_partial_result(env):
    p = env["portal"](stock(35)); p.fail[2] = FakeResponse(text="<html>Wartung</html>")
    r = ibw.fetch(S)
    assert r.outcome == "suspect" and r.http_status == 200 and r.listings == [] and r.present_ids is None

def test_network_error_never_raises(env, monkeypatch):
    def boom(*a, **k): raise OSError("kein Netz")
    monkeypatch.setattr(ibw.requests, "get", boom)
    r = ibw.fetch(S)
    assert r.outcome == "error" and "OSError" in r.error

def test_too_many_pages_is_an_error(env):
    env["portal"](stock((ibw.MAX_PAGES + 1) * 2), per_page=2)
    r = ibw.fetch(S)
    assert r.outcome == "error" and "Seiten" in r.error

def test_flat_shifting_between_pages_is_counted_once(env, monkeypatch):     # Review Focus 5
    p = env["portal"](stock(30))
    orig = p.get
    def shifting(url, params=None, **kw):
        if params["page"] == 2 and not any(i["id"] == 31 for i in p.items):
            p.items.insert(0, item(31))                         # neue Wohnung mitten im Lauf
        return orig(url, params=params, **kw)
    monkeypatch.setattr(ibw.requests, "get", shifting)
    r = ibw.fetch(S)
    got = [l["id"] for l in r.listings]
    assert r.outcome == "ok" and len(got) == len(set(got))


def test_shifted_flat_stays_present_after_a_full_run(env, monkeypatch):
    p = env["portal"](stock(30))
    orig = p.get
    def shifting(url, params=None, **kw):
        if params["page"] == 2 and not any(i["id"] == 31 for i in p.items):
            p.items.insert(0, item(31))
        return orig(url, params=params, **kw)
    monkeypatch.setattr(ibw.requests, "get", shifting)
    r = ibw.fetch(S)
    assert r.outcome == "ok" and "inberlinwohnen-1" in r.present_ids       # Flat 1 rutschte auf Seite 4, nie gesehen
    assert "inberlinwohnen-1" in ibw.fetch(S).present_ids                  # auch im folgenden normalen Lauf

def test_flat_removed_during_full_run_keeps_unseen_flat_present(env, monkeypatch):
    p = env["portal"](stock(30))
    orig = p.get
    def churn(url, params=None, **kw):
        if params["page"] == 2 and any(i["id"] == 30 for i in p.items):
            p.items = [i for i in p.items if i["id"] != 30] + [item(99)]   # 30 weg, 99 neu am Ende
        return orig(url, params=params, **kw)
    monkeypatch.setattr(ibw.requests, "get", churn)
    r = ibw.fetch(S)
    # ID 20 rückte von Seite 2 auf Seite 1 vor und wurde nie gesehen, ist aber noch gelistet
    assert r.outcome == "ok" and "inberlinwohnen-20" in r.present_ids
    assert "inberlinwohnen-20" in ibw.fetch(S).present_ids

def test_backoff_after_exception_in_full_run(env, monkeypatch):
    def boom(*a, **k): raise OSError("kein Netz")
    monkeypatch.setattr(ibw.requests, "get", boom)
    assert ibw.fetch(S).outcome == "error"
    p = env["portal"](stock(35))
    assert ibw.fetch(S).outcome == "ok" and p.calls == [1, 2]

def test_backoff_after_failure_on_page_one(env):
    p = env["portal"](stock(35)); p.fail[1] = FakeResponse(status=503)
    assert ibw.fetch(S).outcome == "error"
    p.fail.clear(); p.calls.clear()
    assert ibw.fetch(S).outcome == "ok" and p.calls == [1, 2]


def test_odd_empty_response_does_not_shrink_remembered_matches(env):
    p = env["portal"](stock(30))
    assert ibw.fetch(S).present_ids == P(*range(1, 31))                    # voller Lauf
    good = p.items
    p.items = []                                                           # Portal meldet einmal leeren Bestand
    r = ibw.fetch(S)
    assert r.outcome == "ok" and r.present_ids == set()
    p.items = good                                                         # Portal wieder normal
    r = ibw.fetch(S)
    assert p.calls[-2:] == [1, 2] and r.present_ids == P(*range(1, 31))    # auch Wohnungen jenseits Seite 1-2


@pytest.fixture
def mono(env, monkeypatch):
    env["mono"] = 0.0
    monkeypatch.setattr(ibw, "_monotonic", lambda: env["mono"])
    return env

def slow_down(env, monkeypatch, seconds):
    orig = ibw.requests.get
    def slow(*a, **k):
        env["mono"] += seconds
        return orig(*a, **k)
    monkeypatch.setattr(ibw.requests, "get", slow)

def test_full_run_over_budget_fails_like_any_failed_full_run(mono, monkeypatch):
    p = mono["portal"](stock(35))
    slow_down(mono, monkeypatch, 400)                                      # Seite 3 beginnt nach 800 s
    r = ibw.fetch(S)
    assert r.outcome == "error" and "voller Lauf zu langsam" in r.error and "3" in r.error and "4" in r.error
    assert r.listings == [] and r.present_ids is None and p.calls == [1, 2]
    p.calls.clear(); mono["now"] = T0 + timedelta(minutes=5)
    assert ibw.fetch(S).outcome == "ok" and p.calls == [1, 2]              # normaler Lauf dazwischen
    p.calls.clear(); mono["now"] = T0 + timedelta(seconds=ibw.FULL_RETRY_SECONDS)
    mono["mono"] = 0.0; monkeypatch.setattr(ibw.requests, "get", p.get)
    assert ibw.fetch(S).outcome == "ok" and p.calls == [1, 2, 3, 4]        # neuer voller Versuch

def test_normal_run_ignores_the_budget(mono, monkeypatch):
    p = mono["portal"](stock(35)); ibw.fetch(S); p.calls.clear()
    slow_down(mono, monkeypatch, 10_000)
    r = ibw.fetch(S)
    assert r.outcome == "ok" and p.calls == [1, 2]

def test_full_run_logs_progress_every_ten_pages(env, caplog):
    import logging
    env["portal"](stock(30), per_page=2)                                   # 15 Seiten
    with caplog.at_level(logging.INFO):
        assert ibw.fetch(S).outcome == "ok"
    msgs = [m for m in caplog.messages if "voller Lauf: Seite" in m]
    assert msgs == ["[inberlinwohnen] [L] voller Lauf: Seite 10/15"]


# --- Hinweis "Bestandsabgleich" bei wiederholt gescheiterten vollen Läufen ----

def test_successful_full_run_reports_inventory_fine(env):
    env["portal"](stock(35))
    assert ibw.fetch(S).notice == ""

def test_normal_run_without_failures_has_no_notice(env):
    env["portal"](stock(35)); ibw.fetch(S)
    assert ibw.fetch(S).notice is None

def test_notice_from_the_third_failed_full_run_on(env):
    p = env["portal"](stock(35))
    assert ibw.FULL_FAILURES_BEFORE_NOTICE == 3
    p.fail[4] = FakeResponse(status=500)
    for _ in range(2):
        assert ibw.fetch(S).notice is None
        env["now"] += timedelta(minutes=5)
        assert ibw.fetch(S).notice is None
        env["now"] += timedelta(seconds=ibw.FULL_RETRY_SECONDS)
    assert ibw.fetch(S).notice is None                    # dritter Fehlschlag selbst
    env["now"] += timedelta(minutes=5)
    r = ibw.fetch(S)
    assert r.outcome == "ok" and "3-mal" in r.notice and "HTTP 500 auf Seite 4" in r.notice

def test_successful_full_run_clears_the_notice(env):
    p = env["portal"](stock(35))
    p.fail[4] = FakeResponse(status=500)
    for _ in range(3):
        ibw.fetch(S); env["now"] += timedelta(seconds=ibw.FULL_RETRY_SECONDS)
    p.fail.clear()
    assert ibw.fetch(S).notice == ""
    assert ibw.fetch(S).notice is None

def test_exception_in_full_run_counts_as_failure(env, monkeypatch):
    p = env["portal"](stock(35))
    def boom_on_page_4(url, params=None, **kw):
        if params["page"] == 4:
            raise OSError("kein Netz")
        return p.get(url, params=params, **kw)
    monkeypatch.setattr(ibw.requests, "get", boom_on_page_4)
    for _ in range(3):
        assert ibw.fetch(S).outcome == "error"
        env["now"] += timedelta(seconds=ibw.FULL_RETRY_SECONDS)
    # normaler Lauf (nur Seiten 1-2) klappt, der volle Versuch ist erst später wieder fällig
    env["now"] -= timedelta(seconds=ibw.FULL_RETRY_SECONDS - 60)
    r = ibw.fetch(S)
    assert r.outcome == "ok" and "OSError" in r.notice
