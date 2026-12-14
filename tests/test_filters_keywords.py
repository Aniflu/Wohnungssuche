import logging

from collector import filters


def excluded(title, description=""):
    return filters.matched_exclude_keyword(
        {"title": title, "description": description}, {}
    )


def test_unbefristeter_mietvertrag_bleibt():
    assert excluded("Wohnung", "Unbefristeter Mietvertrag") is None


def test_befristet_fliegt():
    assert excluded("Wohnung", "befristet bis 2027") == "befristet"


def test_unmoebliert_bleibt():
    assert excluded("Wohnung", "unmöbliert, mit Balkon") is None


def test_moebliert_fliegt():
    assert excluded("Wohnung", "voll möbliert") == "möbliert"


def test_temporary_fliegt():
    assert excluded("Temporary Flat in Wedding") == "temporary"


def test_wg_geeignet_bleibt():
    assert excluded("4-Zimmer-Wohnung in WG-geeigneter Lage") is None
    assert excluded("Wohnung in WG geeignet") is None


def test_zimmer_in_wg_fliegt():
    assert excluded("Zimmer in WG frei") == "in wg"


def test_leerzeichen_stichwort_bleibt_wie_bisher():
    assert excluded("Flat", "for 6 months") == " months"


def test_zusammenfassung_als_eine_info_zeile(caplog):
    items = [
        {"title": "Zimmer in WG frei", "description": ""},
        {"title": "befristet", "description": ""},
        {"title": "Zwischenmiete", "description": ""},
        {"title": "Normale Wohnung", "description": ""},
        {"title": "Normale Wohnung 2", "description": ""},
        {"title": "Nochmal befristet", "description": ""},
    ]
    with caplog.at_level(logging.INFO, logger=filters.log.name):
        kept = filters.apply_keyword_filter(items, {})
    assert len(kept) == 2
    infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert len(infos) == 1
    assert "4 Inserate per Stichwort ausgeschlossen" in infos[0]
    assert "befristet ×2" in infos[0]
