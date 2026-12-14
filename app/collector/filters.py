"""Stichwort-Filter für Inserate (WG-Zimmer, Zwischenmieten, Gesuche)."""

import logging

log = logging.getLogger(__name__)

# Kleinanzeigen filtert Zimmeranzahl/Tausch nur lose: WG-Zimmer (Vermietung
# nur eines Raums) und Zwischenmiete/Untermiete (befristete Vermietung)
# tauchen trotzdem in den Ergebnissen auf, weil sie zur Kategorie
# "Wohnung mieten" gehören und die Zimmerzahl der Gesamtwohnung angeben.
# Wird daher zusätzlich per Stichwort auf Titel+Beschreibung gefiltert.
DEFAULT_EXCLUDE_KEYWORDS = [
    "wg-zimmer", "wg zimmer", "in wg", "private room", "privatzimmer",
    "zwischenmiete", "untermiete", "befristet", "befristung",
    # Nachmieter-Inserate sind zwar Angebote, aber praktisch immer eine
    # Übernahme/Zwischenmiete. Verifiziert an echten Daten: alle 7 Treffer,
    # die nur über die Beschreibung matchen, waren echt (keine Fehltreffer).
    # "nachmiete" statt "nachmieter", damit auch "(Nachmiete)" greift.
    "nachmiete",
    "auf zeit", "zeitmiete", "zwischenmieter", "temporär", "temporaer",
    "sublease", "sublet",
    # Englischsprachige Kurzzeit-Inserate; "monate" bewusst NICHT in der Liste,
    # das würde auf "3 Monate Kaution" in normalen Angeboten fehlschlagen.
    " months", "eine woche", " a week",
    # Möbliert ist auf kleinanzeigen fast durchgehend Kurzzeit-/Zwischenmiete.
    "möbliert", "moebliert", "furnished",
]

# Gesuche (jemand sucht eine Wohnung) landen trotz Kategorie "Wohnung mieten"
# in den Ergebnissen: kleinanzeigen liefert je nach Abruf Angebote und Gesuche
# gemischt aus, auch ohne "anzeige:gesuche" in der URL (im Log nachgewiesen).
# Nur gegen den TITEL geprüft — in Beschreibungen ist "Sie suchen ..." als
# Werbetext viel zu häufig, das würde massenhaft Fehltreffer erzeugen.
DEFAULT_EXCLUDE_TITLE_KEYWORDS = [
    "gesuch", "gesucht", "suche ", "suchen ", "sucht ",
]



def _normalize(text: str) -> str:
    """Kleinschreibung + Umlaute auf ae/oe/ue, damit Stichwörter unabhängig
    von der Schreibweise greifen ("möbliert" == "moebliert")."""
    text = text.lower()
    for umlaut, ersatz in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(umlaut, ersatz)
    return text


def matched_exclude_keyword(listing: dict, search: dict) -> str | None:
    """Prüft ein Inserat gegen die Ausschluss-Stichwörter einer Suche.
    Gibt das erste treffende Stichwort zurück, sonst None."""
    exclude_keywords = search.get("exclude_keywords", DEFAULT_EXCLUDE_KEYWORDS)
    exclude_title_keywords = search.get("exclude_title_keywords", DEFAULT_EXCLUDE_TITLE_KEYWORDS)

    title = _normalize(listing.get("title", ""))
    full = _normalize(f"{listing.get('title', '')} {listing.get('description', '')}")

    for kw in exclude_title_keywords:
        if _normalize(kw) in title:
            return kw
    for kw in exclude_keywords:
        if _normalize(kw) in full:
            return kw
    return None


def apply_keyword_filter(listings: list, search: dict) -> list:
    """Entfernt WG-Zimmer, Zwischenmieten und Gesuche aus einer Trefferliste."""
    kept = []
    for l in listings:
        kw = matched_exclude_keyword(l, search)
        if kw:
            log.debug(f"Gefiltert (»{kw}«): {l.get('title', '')[:70]}")
        else:
            kept.append(l)
    return kept


def area_match(plz, rooms, search: dict) -> bool:
    """Gebietsfilter für Quellen, die den ganzen Bestand liefern: Postleitzahl
    aus search["plz"] (fehlt/leer = jede) und Zimmer zwischen min_rooms und
    max_rooms (fehlt = keine Grenze). Unbekannte Zimmerzahl passt – lieber
    eins zu viel als eins verpasst. PLZ werden als Text verglichen, in der
    Konfiguration sind auch Zahlen erlaubt."""
    plz_list = search.get("plz") or []
    if isinstance(plz_list, (str, int)):
        plz_list = [plz_list]
    wanted = {str(p).strip() for p in plz_list}
    if wanted and str(plz).strip() not in wanted:
        return False
    if rooms is None:
        return True
    min_rooms = search.get("min_rooms")
    max_rooms = search.get("max_rooms")
    if min_rooms is not None and rooms < min_rooms:
        return False
    if max_rooms is not None and rooms > max_rooms:
        return False
    return True
