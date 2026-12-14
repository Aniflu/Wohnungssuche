"""Gemeinsamer Unterbau für vonovia.de und deutsche-wohnen.com (gleiche
Konzern-API): Zugangsschlüssel holen, Liste seitenweise abrufen, Einträge in
Inserate umwandeln. Die Quellen-Module sind dünn und geben nur eine Marke
(`Brand`) mit.

Die Liste kennt weder Postleitzahl noch Zimmerbereich als Filter, deshalb
wird der ganze Berliner Mietbestand geholt und lokal gefiltert
(filters.area_match). present_ids ist der Bestand vor diesen Filtern."""

import json
import logging
from dataclasses import dataclass

import requests

from collector import filters
from collector.sources.base import FetchResult

log = logging.getLogger(__name__)

TOKEN_PATH = "/api/real-estate/search-token"
COMMON_PARAMS = (
    "rentType=miete&city=Berlin&immoType=wohnung&priceMax=9999&sizeMin=0&minRooms=1"
    "&floor=Beliebig&subsidizedHousingPermit=egal&disabilityAccess=egal&balcony=egal"
    "&furnished=0&seniorFriendly=0"
)
PAGE_LIMIT = 50
MAX_PAGES = 10
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json",
    "Accept-Language": "de-DE,de;q=0.9",
}


@dataclass(frozen=True)
class Brand:
    name: str
    origin: str
    list_path: str
    data_set: str
    extra_params: str
    detail_base: str


def _format_price(value) -> str:
    if value is None:
        return ""
    return f"{int(float(value) + 0.5):,}".replace(",", ".") + " € kalt"


def _format_description(rooms, size) -> str:
    parts = []
    if rooms is not None:
        rooms = float(rooms)
        rooms_text = str(int(rooms)) if rooms == int(rooms) else str(rooms).replace(".", ",")
        parts.append(f"{rooms_text} Zimmer")
    if size is not None:
        parts.append(f"{float(size):.2f}".replace(".", ",") + " m²")
    return ", ".join(parts)


def _format_location(entry: dict) -> str:
    """"Straße, PLZ Ort"; fehlende/null-Teile entfallen (kein Text "None")."""
    plz_ort = " ".join(str(p).strip() for p in (entry.get("plz"), entry.get("ort")) if p)
    return ", ".join(p for p in ((entry.get("strasse") or "").strip(), plz_ort) if p)


def _to_listing(entry: dict, brand: Brand, search: dict) -> dict:
    return {
        "id": f"{brand.name}-{entry['wrk_id']}",
        "source": brand.name,
        "title": (entry.get("titel") or "").strip(),
        "price": _format_price(entry.get("preis")),
        "location": _format_location(entry),
        "description": _format_description(entry.get("anzahl_zimmer"), entry.get("groesse")),
        "url": f"{brand.detail_base}/{entry['slug']}",
        "image": entry.get("preview_img_url") or "",
        "search_name": search.get("name", ""),
    }


def _is_rental(entry: dict) -> bool:
    return str(entry.get("vermarktungsart_miete")) == "1"


def parse_entries(entries: list, brand: Brand, search: dict) -> tuple[list, set, int, int]:
    """Wandelt Listeneinträge um. Gibt (Inserate nach Filtern, present_ids,
    Anzahl lesbarer Mietangebote, unlesbare) zurück. Keine Mietangebote werden
    still übersprungen. Bei Mietangeboten gilt die wrk_id sofort als vorhanden,
    auch wenn der Rest nicht lesbar ist (zählt dann als unlesbar)."""
    candidates = []
    present = set()
    readable = 0
    unreadable = 0
    for entry in entries:
        try:
            if not isinstance(entry, dict):
                raise ValueError("kein Objekt")
            if not _is_rental(entry):
                continue
            if entry.get("wrk_id"):
                present.add(f"{brand.name}-{entry['wrk_id']}")
            else:
                raise ValueError("wrk_id fehlt")
            if not entry.get("slug"):
                raise ValueError("slug fehlt")
            listing = _to_listing(entry, brand, search)
            rooms = entry.get("anzahl_zimmer")
            rooms = float(rooms) if rooms is not None else None
        except Exception as e:
            unreadable += 1
            log.debug(f"[{brand.name}] Eintrag nicht lesbar: {e}")
            continue
        readable += 1
        if filters.area_match(entry.get("plz"), rooms, search):
            candidates.append(listing)
    if unreadable:
        log.warning(f"[{brand.name}] {unreadable} Einträge nicht lesbar")
    # Standard dieser Quelle: keine Ausschlüsse (wie Gewobag).
    listings = filters.apply_keyword_filter(candidates, {
        "exclude_keywords": search.get("exclude_keywords", []),
        "exclude_title_keywords": search.get("exclude_title_keywords", []),
    }, label=brand.name)
    return listings, present, readable, unreadable


def parse_page(text: str, brand: Brand, search: dict) -> tuple[list, set, int, bool, int | None, int]:
    """Liest eine Listenseite (JSON-Text). Gibt (Inserate, present_ids,
    raw_count, page_ok, count laut Server, Anzahl Einträge der Seite) zurück.
    Die Abfrage verlangt nur Mietangebote: eine Seite mit Einträgen, aber ohne
    ein lesbares Mietangebot, deutet auf einen Formatwechsel."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return [], set(), 0, False, None, 0
    entries = data.get("results") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return [], set(), 0, False, None, 0
    listings, present, raw_count, unreadable = parse_entries(entries, brand, search)
    page_ok = not (entries and raw_count == 0)
    if not page_ok:
        log.warning(f"[{brand.name}] {len(entries)} Einträge, aber kein lesbares Mietangebot "
                    f"({unreadable} nicht lesbar) – Formatwechsel?")
    count = None
    try:
        count = int(data["paging"]["info"]["count"])
    except (KeyError, TypeError, ValueError):
        pass
    return listings, present, raw_count, page_ok, count, len(entries)


def fetch_brand(brand: Brand, search: dict) -> FetchResult:
    """Holt Zugangsschlüssel und blättert durch die Liste. Wirft nie."""
    name = search.get("name")
    step = "Zugangsschlüssel"
    status = None
    try:
        with requests.Session() as session:
            resp = session.get(f"{brand.origin}{TOKEN_PATH}?dataSet={brand.data_set}",
                               headers=HEADERS, timeout=20)
            status = resp.status_code
            if status != 200:
                log.warning(f"[{brand.name}] [{name}] {step}: HTTP {status}")
                return FetchResult.failed(f"{step}: HTTP {status}", status)
            try:
                token = resp.json().get("token")
            except (ValueError, AttributeError):
                token = None
            if not isinstance(token, str) or not token:
                log.warning(f"[{brand.name}] [{name}] {step}: kein token")
                return FetchResult.failed(f"{step}: kein token", status)

            headers = {**HEADERS, "x-von-search-token": token}
            listings, present, raw_count = [], set(), 0
            offset = 0
            received = 0
            for page_no in range(1, MAX_PAGES + 1):
                step = f"Liste Seite {page_no}"
                url = (f"{brand.origin}{brand.list_path}?{COMMON_PARAMS}{brand.extra_params}"
                       f"&limit={PAGE_LIMIT}&offset={offset}")
                resp = session.get(url, headers=headers, timeout=20)
                status = resp.status_code
                if status != 200:
                    log.warning(f"[{brand.name}] [{name}] {step}: HTTP {status}")
                    return FetchResult.failed(f"{step}: HTTP {status}", status)
                page_listings, page_present, page_raw, page_ok, count, n_entries = \
                    parse_page(resp.text, brand, search)
                listings += page_listings
                present |= page_present
                raw_count += page_raw
                if not page_ok:
                    log.warning(f"[{brand.name}] [{name}] {step}: Antwort nicht lesbar")
                    return FetchResult(listings, raw_count, status, False, present_ids=present)
                offset += PAGE_LIMIT
                received += n_entries
                if count is None:
                    log.warning(f"[{brand.name}] [{name}] {step}: Gesamtzahl (count) fehlt – "
                                f"Vollständigkeit nicht prüfbar")
                    return FetchResult(listings, raw_count, status, False, present_ids=present)
                if received >= count:
                    log.info(f"[{brand.name}] [{name}] {len(listings)}/{raw_count} Inserate nach Filtern")
                    return FetchResult(listings, raw_count, status, True, present_ids=present)
                if n_entries < PAGE_LIMIT:
                    log.warning(f"[{brand.name}] [{name}] {received} von {count} Einträgen erhalten "
                                f"– Bestand unvollständig")
                    return FetchResult(listings, raw_count, status, False, present_ids=present)
            log.warning(f"[{brand.name}] [{name}] Mehr als {MAX_PAGES} Seiten")
            return FetchResult.failed(f"Mehr als {MAX_PAGES} Seiten – Bestand unvollständig", 200)
    except Exception as e:
        log.warning(f"[{brand.name}] [{name}] {step}: {type(e).__name__}: {e}")
        return FetchResult.failed(f"{step}: {type(e).__name__}: {e}", status)
