import pytest

from collector.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def listing(id="kleinanzeigen-1", source="kleinanzeigen", **over):
    base = {
        "id": id,
        "source": source,
        "title": "2 Zimmer Altbau",
        "price": "1.000 €",
        "location": "10115 Berlin",
        "description": "Schöne Wohnung",
        "url": f"https://example.org/{id}",
        "image": "https://example.org/img.jpg",
        "search_name": "suche-1",
    }
    base.update(over)
    return base


# ── Fake-HTTP-Antworten für Quellen-Tests (kein Netzwerk) ─────────────────────
class FakeResponse:
    def __init__(self, status=200, text="", url="https://example.org/", history=None, json_data=None, content=None):
        self.status_code = status
        self.text = text
        self.content = content if content is not None else text.encode("utf-8")
        self.url = url
        self.history = history or []
        self._json = json_data

    def json(self):
        if self._json is None:
            raise ValueError("kein JSON")
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)


def returns(status=200, text="", **kw):
    """Ersatz für requests.get/post: liefert immer dieselbe FakeResponse."""
    resp = FakeResponse(status=status, text=text, **kw)
    return lambda *a, **k: resp


def raises(exc):
    """Ersatz für requests.get/post: wirft die übergebene Exception."""
    def _raise(*a, **k):
        raise exc
    return _raise


def capture_get(monkeypatch, module, status=200, text="", **kw):
    """Ersetzt module.requests.get, merkt sich url/Argumente und liefert eine
    FakeResponse. Rückgabe: dict mit "url", "headers", "kwargs", "calls"."""
    seen = {"calls": 0}
    resp = FakeResponse(status=status, text=text, **kw)

    def fake_get(url, *a, **k):
        seen["calls"] += 1
        seen["url"] = url
        seen["headers"] = k.get("headers", {})
        seen["kwargs"] = k
        return resp

    monkeypatch.setattr(module.requests, "get", fake_get)
    return seen


def capture_post(monkeypatch, module, status=200, text="", **kw):
    """Wie capture_get, aber für module.requests.post; merkt sich zusätzlich
    "json" (Körper) und "timeout"."""
    seen = {"calls": 0}
    resp = FakeResponse(status=status, text=text, **kw)

    def fake_post(url, *a, **k):
        seen["calls"] += 1
        seen["url"] = url
        seen["headers"] = k.get("headers", {})
        seen["json"] = k.get("json")
        seen["timeout"] = k.get("timeout")
        seen["kwargs"] = k
        return resp

    monkeypatch.setattr(module.requests, "post", fake_post)
    return seen


class FakeSession:
    """Ersatz für requests.Session: gibt die Antworten der Reihe nach zurück
    und merkt sich die Aufrufe als (url, kwargs)."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kw):
        self.calls.append((url, kw))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
