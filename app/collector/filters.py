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
    "temporary",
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


def _contains_keyword(keyword: str, text: str) -> bool:
    """Enthält der (normalisierte) Text das (normalisierte) Stichwort?
    Beginnt das Stichwort mit einem Buchstaben, greift es nur am Wortanfang
    ("unbefristet" trifft nicht "befristet"); Stichwörter mit führendem
    Leerzeichen oder Ziffer bleiben reine Teilstring-Treffer. "in wg" trifft
    nicht, wenn "-geeign"/" geeign" folgt (WG-geeignete Wohnung)."""
    start = text.find(keyword)
    while start != -1:
        end = start + len(keyword)
        at_word_start = (not keyword[0].isalpha()
                         or start == 0 or not text[start - 1].isalpha())
        wg_geeignet = (keyword == "in wg"
                       and text.startswith(("-geeign", " geeign"), end))
        if at_word_start and not wg_geeignet:
            return True
        start = text.find(keyword, start + 1)
    return False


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
        if _contains_keyword(_normalize(kw), full):
            return kw
    return None


def apply_keyword_filter(listings: list, search: dict) -> list:
    """Entfernt WG-Zimmer, Zwischenmieten und Gesuche aus einer Trefferliste."""
    kept = []
    counts: dict[str, int] = {}
    for l in listings:
        kw = matched_exclude_keyword(l, search)
        if kw:
            log.debug(f"Gefiltert (»{kw}«): {l.get('title', '')[:70]}")
            counts[kw] = counts.get(kw, 0) + 1
        else:
            kept.append(l)
    if counts:
        detail = ", ".join(f"{kw.strip()} ×{n}" for kw, n in counts.items())
        log.info(f"{sum(counts.values())} Inserate per Stichwort ausgeschlossen: {detail}")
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
