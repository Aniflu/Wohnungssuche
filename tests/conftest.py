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
