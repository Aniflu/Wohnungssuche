"""immobilienscout24.de über die Mobile-App-API (keine Browser-Schutzschicht).

Die Liste kommt per POST, sortiert nach Erstveröffentlichung; es wird nur die
erste Seite (100 Einträge) geholt. Die Quelle ist daher "partial": Fehlendes
heißt nicht "weg". PLZ und Zimmerbereich werden zusätzlich lokal geprüft
(filters.area_match), weil die Adresse nur als Textzeile vorliegt."""

import json
import logging
import re
from urllib.parse import urlencode

import requests

from collector import filters
from collector.sources.base import FetchResult

log = logging.getLogger(__name__)

NAME = "immoscout24"
INVENTORY_MODE = "partial"

API = "https://api.mobile.immobilienscout24.de"
SEARCH_USER_AGENT = "ImmoScout_28.9_27.2_._"
EXPOSE_USER_AGENT = "ImmoScout_27.3_26.0_._"
ID_PREFIX = "immoscout24-"

# "Nachmieter gesucht" ist hier meist eine normale Wohnung, deshalb nicht ausschließen.
DEFAULT_EXCLUDE_KEYWORDS_IS24 = [k for k in filters.DEFAULT_EXCLUDE_KEYWORDS if k != "nachmiete"]


def _search_url(search: dict) -> str:
    params = {
        "searchType": "region",
        "realestatetype": "apartmentrent",
        "pricetype": "calculatedtotalrent",
        "geocodes": "/de/berlin/berlin",
    }
    min_rooms, max_rooms = search.get("min_rooms"), search.get("max_rooms")
    if min_rooms is not None or max_rooms is not None:
        low = f"{float(min_rooms):.1f}" if min_rooms is not None else ""
        high = f"{float(max_rooms):.1f}" if max_rooms is not None else ""
        params["numberofrooms"] = f"{low}-{high}"
    params.update({"sorting": "-firstactivation", "pagenumber": "1", "pagesize": "100"})
    return f"{API}/search/list?" + urlencode(params)


def _attribute(attributes, unit: str) -> str:
    """Wert des Attributs mit dem Einheitszeichen, mit normalen Leerzeichen."""
    for attr in attributes or []:
        value = attr.get("value") if isinstance(attr, dict) else None
        if isinstance(value, str) and unit in value:
            return value.replace("\xa0", " ").strip()
    return ""


def _parse_rooms(value: str) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", value)
    return float(m.group().replace(",", ".")) if m else None


def _rooms_text(rooms: float) -> str:
    return str(int(rooms)) if rooms == int(rooms) else str(rooms).replace(".", ",")


def _to_listing(item: dict, search: dict) -> tuple[dict, str | None, float | None]:
    expose_id = str(item["id"])
    address = (item.get("address") or {}).get("line") or ""
    attributes = item.get("attributes")
    price = _attribute(attributes, "€")
    area = _attribute(attributes, "m²")
    rooms = _parse_rooms(_attribute(attributes, "Zi."))

    parts = []
    if rooms is not None:
        parts.append(f"{_rooms_text(rooms)} Zimmer")
    if area:
        parts.append(area)
    description = ", ".join(parts)
    if "isPrivate" in item:
        description += " · privat" if item["isPrivate"] else " · gewerblich"

    m = re.search(r"\b\d{5}\b", address)
    listing = {
        "id": f"{ID_PREFIX}{expose_id}",
        "source": NAME,
        "title": (item.get("title") or "").strip() or "–",
        "price": f"{price} warm" if price else "",
        "location": address,
        "description": description,
        "url": f"https://www.immobilienscout24.de/expose/{expose_id}",
        "image": (item.get("titlePicture") or {}).get("preview") or "",
        "search_name": search.get("name", ""),
    }
    return listing, (m.group() if m else None), rooms


def parse(text: str, search: dict) -> tuple[list, int, bool]:
    """Liest die Antwort der Listen-API. Gibt (Inserate nach Filtern,
    raw_count = lesbare Einträge, page_ok) zurück."""
    name = search.get("name")
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        log.warning(f"[{NAME}] [{name}] Antwort ist kein JSON – App-Kennung abgelehnt?")
        return [], 0, False
    entries = data.get("resultListItems") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        log.warning(f"[{NAME}] [{name}] Antwort ohne Liste (resultListItems) – Formatwechsel?")
        return [], 0, False
    try:
        total = int(data.get("totalResults") or 0)
    except (TypeError, ValueError):
        total = 0

    candidates = []
    readable = 0
    with_plz = 0
    unreadable = 0
    for entry in entries:
        try:
            if isinstance(entry, dict) and entry.get("type") != "EXPOSE_RESULT":
                continue  # Werbung o. Ä.: weder lesbar noch unlesbar
            if not isinstance(entry, dict):
                raise ValueError("kein Objekt")
            item = entry.get("item")
            if not isinstance(item, dict) or not item.get("id"):
                raise ValueError("id fehlt")
            listing, plz, rooms = _to_listing(item, search)
        except Exception as e:
            unreadable += 1
            log.debug(f"[{NAME}] Eintrag nicht lesbar: {e}")
            continue
        readable += 1
        with_plz += plz is not None
        if filters.area_match(plz, rooms, search):
            candidates.append(listing)
    if unreadable:
        log.warning(f"[{NAME}] [{name}] {unreadable} Einträge nicht lesbar")

    page_ok = True
    if not entries:
        # Die Suche deckt ganz Berlin ab (~2000 Treffer): eine leere Antwort ist Sperre oder Defekt.
        log.warning(f"[{NAME}] [{name}] leere Trefferliste ({total} Treffer gemeldet) – Sperre oder Formatwechsel?")
        page_ok = False
    elif readable == 0:
        log.warning(f"[{NAME}] [{name}] {len(entries)} Einträge, aber keiner lesbar – Formatwechsel?")
        page_ok = False
    elif with_plz == 0:
        log.warning(f"[{NAME}] [{name}] kein Eintrag mit PLZ in der Adresse – Formatwechsel?")
        page_ok = False

    listings = filters.apply_keyword_filter(candidates, {
        "exclude_keywords": search.get("exclude_keywords", DEFAULT_EXCLUDE_KEYWORDS_IS24),
        "exclude_title_keywords": search.get("exclude_title_keywords", []),
    }, label=NAME)
    return listings, readable, page_ok


def fetch(search: dict) -> FetchResult:
    """Ein POST auf die Listen-API. Wirft nie."""
    name = search.get("name")
    try:
        resp = requests.post(
            _search_url(search),
            headers={"User-Agent": SEARCH_USER_AGENT, "Accept": "application/json",
                     "Content-Type": "application/json"},
            json={"supportedResultListType": [], "userData": {}},
            timeout=30,
        )
        status = resp.status_code
        if status != 200:
            log.warning(f"[{NAME}] [{name}] HTTP {status}")
            return FetchResult.failed(f"HTTP {status}", http_status=status)
        listings, raw_count, page_ok = parse(resp.content.decode("utf-8", errors="replace"), search)
        log.info(f"[{NAME}] [{name}] {len(listings)}/{raw_count} Inserate nach Filtern")
        return FetchResult(listings, raw_count, 200, page_ok)
    except Exception as e:
        log.warning(f"[{NAME}] [{name}] {type(e).__name__}: {e}")
        return FetchResult.failed(f"{type(e).__name__}: {e}")


def check_alive(listing: dict) -> str:
    """Einzelprüfung über die Expose-API: "alive", "gone" (nur bei HTTP 404)
    oder "unknown" (alles andere, auch 200 ohne JSON). Wirft nie."""
    expose_id = str(listing.get("id", "")).removeprefix(ID_PREFIX)
    url = f"{API}/expose/{expose_id}"
    try:
        resp = requests.get(
            url, headers={"User-Agent": EXPOSE_USER_AGENT, "Accept": "application/json"}, timeout=20)
        if resp.status_code == 404:
            return "gone"
        if resp.status_code != 200:
            log.debug(f"[{NAME}] Unklar (HTTP {resp.status_code}) bei {url}")
            return "unknown"
        if isinstance(resp.json(), dict):
            return "alive"
        log.debug(f"[{NAME}] Unklar (kein JSON-Objekt) bei {url}")
        return "unknown"
    except Exception as e:
        log.debug(f"[{NAME}] Unklar ({type(e).__name__}) bei {url}: {e}")
        return "unknown"
