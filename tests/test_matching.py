import pytest
from collector.matching import match_key

@pytest.mark.parametrize("lid,url,expected", [
    ("howoge-10490", "https://www.howoge.de/immobiliensuche/wohnungssuche/detail/1770-24031-134.html", "howoge.de/1770-24031-134"),
    ("inberlinwohnen-25534", "https://www.howoge.de/wohnungen-gewerbe/wohnungssuche/detail/1770-24031-134.html?t=ibw", "howoge.de/1770-24031-134"),
    ("gewobag-1000-00186-0101-0140", "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/1000-00186-0101-0140/", "gewobag.de/1000-00186-0101-0140"),
    ("inberlinwohnen-1", "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/1000-00186-0101-0140", "gewobag.de/1000-00186-0101-0140"),
    ("inberlinwohnen-2", "https://GEWOBAG.de/x/ABC-1.HTML", "gewobag.de/abc-1"),
    # andere Domains: nie zusammenfassen
    ("inberlinwohnen-25533", "https://www.gesobau.de/?immo_ref=10-00919", "inberlinwohnen-25533"),
    ("inberlinwohnen-25536", "https://www.degewo.de/de/properties/W1300-42001-0195-0503.html", "inberlinwohnen-25536"),
    ("123456", "https://www.kleinanzeigen.de/s-anzeige/titel/123456-203-3491", "123456"),
    # Portal verlinkt nur eine allgemeine Anbieterseite (kein Objektsegment mit Ziffer) -> ID
    ("inberlinwohnen-3", "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/", "inberlinwohnen-3"),
    ("inberlinwohnen-4", "https://www.howoge.de/wohnungen-gewerbe/wohnungssuche.html", "inberlinwohnen-4"),
    # kein Pfadsegment / kaputte URL / leer -> ID
    ("howoge-1", "https://www.howoge.de/", "howoge-1"),
    ("howoge-2", "", "howoge-2"),
    ("howoge-3", "kein link", "howoge-3"),
    ("x", "https://nothowoge.de/a/b", "x"),
])
def test_match_key(lid, url, expected):
    assert match_key(lid, url) == expected
