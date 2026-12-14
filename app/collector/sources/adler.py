"""Quelle adler-group.com (Suchergebnis-HTML). Gesamtbestand Berlin; Filter nach
Postleitzahl und Zimmern lokal (filters.area_match).

Die Ergebnisseite listet alle Berliner Mietwohnungen in einer Antwort. Eine
Seite mit Zähler, aber ohne lesbare Karten, gilt als kaputt – sonst würde
der Bestand still leergeräumt."""

import logging
import re
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from collector import filters
from collector.sources.base import FetchResult

log = logging.getLogger(__name__)

NAME = "adler"
INVENTORY_MODE = "complete"

SEARCH_URL = "https://www.adler-group.com/suche/wohnung?tx_adleropenimmo_filterbig%5Bsearch%5D%5Bcity%5D=Berlin"
ORIGIN = "https://www.adler-group.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "de-DE,de;q=0.9",
}

AREA_RE = re.compile(r"([\d.,]+)\s*qm")
PLZ_RE = re.compile(r"^(\d{5})\s")
ROOMS_RE = re.compile(r"^(\d+(?:,\d+)?)(\s*Zimmer)?$")
PRICE_RE = re.compile(r"[\d.,]+")
IMAGE_RE = re.compile(r"url\(['\"]?(.*?)['\"]?\)")
# Die Ergebnisseite braucht zeitweise über 20 s (gemessen 2026-12-14).
TIMEOUT_SECONDS = 45


def _text(node) -> str:
    return " ".join(node.get_text().split())


def _rooms_text(rooms: float) -> str:
    return str(int(rooms)) if rooms == int(rooms) else str(rooms).replace(".", ",")


def _to_listing(card, search: dict) -> tuple[dict, str, float | None]:
    """Liest eine Karte. Gibt (Inserat, PLZ, Zimmer) zurück. Wirft, wenn ID,
    Link oder PLZ fehlen."""
    object_id = card["data-object-id"]
    link = card.select_one(".object-headline a")
    if link is None or not link.get("href"):
        raise ValueError("Link fehlt")
    cells = [_text(td) for td in card.select("table td")]
    street = cells[0] if cells else ""
    plz_cell = next((c for c in cells if PLZ_RE.match(c)), None)
    if plz_cell is None:
        raise ValueError("PLZ fehlt")
    plz = PLZ_RE.match(plz_cell).group(1)
    area = next((m.group(1) for c in cells if (m := AREA_RE.search(c))), None)
    rooms_raw = next((m.group(1) for c in cells if (m := ROOMS_RE.match(c))), None)
    price_cell = next((c for c in cells if "€" in c), "")
    price_num = PRICE_RE.search(price_cell)
    rooms = float(rooms_raw.replace(",", ".")) if rooms_raw else None

    parts = []
    if rooms_raw:
        parts.append(f"{_rooms_text(rooms)} Zimmer")
    if area:
        parts.append(f"{area} m²")

    image = ""
    img_div = card.select_one(".single-object-preview-image")
    if img_div is not None:
        m = IMAGE_RE.search(img_div.get("style", ""))
        if m:
            image = m.group(1)

    listing = {
        "id": f"{NAME}-{object_id}",
        "source": NAME,
        "title": _text(card.select_one("h3")) if card.select_one("h3") else "",
        "price": f"{price_num.group(0)} €" if price_num else "",
        "location": f"{street}, {plz_cell}",
        "description": ", ".join(parts),
        "url": urljoin(ORIGIN, link["href"]),
        "image": image,
        "search_name": search.get("name", ""),
    }
    return listing, plz, rooms


def parse_page(text: str, search: dict) -> tuple[list, set, int, bool]:
    """Liest die Ergebnisseite. Gibt (Inserate nach Filtern, present_ids,
    raw_count, page_ok) zurück."""
    soup = BeautifulSoup(text, "html.parser")
    name = search.get("name")
    counter_node = soup.select_one("span.object-found-count")
    try:
        counter = int(_text(counter_node)) if counter_node is not None else None
    except ValueError:
        counter = None

    cards = soup.select("div.single-object")
    candidates = []
    present = set()
    readable = 0
    unreadable = 0
    for card in cards:
        try:
            object_id = card.get("data-object-id")
            if not object_id:
                raise ValueError("data-object-id fehlt")
            # Sobald die ID bekannt ist, gilt das Inserat als vorhanden – auch
            # wenn der Rest der Karte nicht lesbar ist.
            if f"{NAME}-{object_id}" in present:
                continue  # dieselbe Karte zweimal in der Seite
            present.add(f"{NAME}-{object_id}")
            listing, plz, rooms = _to_listing(card, search)
        except Exception as e:
            unreadable += 1
            log.debug(f"[{NAME}] [{name}] Karte nicht lesbar: {e}")
            continue
        readable += 1
        if filters.area_match(plz, rooms, search):
            candidates.append(listing)
    if unreadable:
        log.warning(f"[{NAME}] [{name}] {unreadable} Karten nicht lesbar")

    page_ok = counter is not None and not (cards and not readable) and counter <= len(present)
    if counter is None:
        log.warning(f"[{NAME}] [{name}] Trefferzähler fehlt – Formatwechsel?")
    elif cards and not readable:
        log.warning(f"[{NAME}] [{name}] Karten vorhanden, aber keine lesbar – Formatwechsel?")
    elif counter > len(present):
        log.warning(f"[{NAME}] [{name}] {counter} Treffer, aber nur {len(present)} erkannte Karten – unvollständig")

    # Standard dieser Quelle: keine Ausschlüsse (wie Gewobag).
    listings = filters.apply_keyword_filter(candidates, {
        "exclude_keywords": search.get("exclude_keywords", []),
        "exclude_title_keywords": search.get("exclude_title_keywords", []),
    }, label=NAME)
    return listings, present, len(present), page_ok


def parse(text: str, search: dict) -> tuple[list, int, bool]:
    listings, _present, raw_count, page_ok = parse_page(text, search)
    return listings, raw_count, page_ok


def fetch(search: dict) -> FetchResult:
    """Holt die Ergebnisseite. Wirft nie."""
    name = search.get("name")
    step = "Ergebnisseite"
    try:
        resp = requests.get(SEARCH_URL, headers=HEADERS, timeout=TIMEOUT_SECONDS)
        status = resp.status_code
        if status != 200:
            log.warning(f"[{NAME}] [{name}] {step}: HTTP {status}")
            return FetchResult.failed(f"HTTP {status}", http_status=status)
        listings, present, raw_count, page_ok = parse_page(resp.text, search)
        if page_ok:
            log.info(f"[{NAME}] [{name}] {len(listings)}/{raw_count} Inserate nach Filtern")
        return FetchResult(listings, raw_count, status, page_ok, present_ids=present)
    except Exception as e:
        log.warning(f"[{NAME}] [{name}] {step}: {type(e).__name__}: {e}")
        return FetchResult.failed(f"{type(e).__name__}: {e}")
