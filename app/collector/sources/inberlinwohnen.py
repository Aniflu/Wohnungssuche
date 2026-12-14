"""Quelle inberlinwohnen.de (Wohnungsfinder der landeseigenen Gesellschaften).
Gesamtbestand: der Finder zeigt alle aktuellen Angebote, Fehlendes gilt daher
als entfernt.

Die Seite ist eine Livewire-Seite: die Daten stehen als HTML-escaptes JSON in
wire:snapshot-Attributen. Je Wohnung gibt es einen Snapshot mit `item`, dazu
einen Listen-Snapshot mit `itemIds` (alle IDs des Bestands) und `itemsPerPage`."""

import html
import json
import logging
import math
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

import requests

from collector import filters
from collector.sources.base import FetchResult

log = logging.getLogger(__name__)

NAME = "inberlinwohnen"
INVENTORY_MODE = "complete"

URL = "https://www.inberlinwohnen.de/wohnungsfinder/"
IMAGE_BASE = "https://www.inberlinwohnen.de/img/"
PREFIX = "inberlinwohnen-"

PAGES_PER_CYCLE = 2         # normaler Lauf: nur die neuesten Seiten
MAX_PAGES = 150             # Sicherheitsgrenze für den vollen Lauf
FULL_RETRY_SECONDS = 3600   # Pause nach einem gescheiterten vollen Lauf
FULL_FAILURES_BEFORE_NOTICE = 3   # so viele volle Läufe in Folge scheitern, dann Hinweis
FULL_RUN_BUDGET_SECONDS = 600   # Zeitgrenze für einen vollen Lauf (blockiert die Sammelschleife)
PROGRESS_EVERY = 10         # Fortschrittszeile im vollen Lauf alle n Seiten
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9",
}

_now = datetime.now      # Stellen für Tests
_sleep = time.sleep
_monotonic = time.monotonic   # Zeitmessung des vollen Laufs, für Tests ersetzbar

_SNAPSHOT_RE = re.compile(r'wire:snapshot="([^"]*)"')


@dataclass
class Page:
    listings: list = field(default_factory=list)  # nach Filtern
    raw_count: int = 0       # alle Wohnungs-Snapshots, lesbar oder nicht
    readable: int = 0
    item_ids: list | None = None
    per_page: int | None = None
    seen_ids: set = field(default_factory=set)   # ids aller lesbaren Wohnungen, vor dem Filtern


def _unwrap(value):
    """Livewire verpackt Listen/Objekte als [wert, {"s": …}]; packt rekursiv aus."""
    if (isinstance(value, list) and len(value) == 2
            and isinstance(value[1], dict) and "s" in value[1]):
        return _unwrap(value[0])
    if isinstance(value, dict):
        return {k: _unwrap(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unwrap(v) for v in value]
    return value


def _snapshot_data(raw: str) -> dict | None:
    try:
        data = _unwrap(json.loads(html.unescape(raw))).get("data")
    except Exception:
        return None
    return data if isinstance(data, dict) else None


_THOUSANDS_RE = re.compile(r"\d{1,3}(\.\d{3})+")


def _number(value) -> float | None:
    """Zahl oder Text als float, sonst None. Text ist deutsch ("1.221,97",
    "2,5", "1.221"), sonst Punkt-Dezimal ("3.5"). nan/inf gelten als unlesbar."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        if "," in text or _THOUSANDS_RE.fullmatch(text):
            text = text.replace(".", "").replace(",", ".")
        value = text
    elif not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _text(value) -> str:
    return str(value).strip() if value not in (None, "") else ""


def _wbs_value(node) -> str | None:
    """Sucht in den verschachtelten details das Objekt mit label "WBS"."""
    if isinstance(node, dict):
        if node.get("label") == "WBS":
            return _text(node.get("value"))
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            found = _wbs_value(child)
            if found is not None:
                return found
    return None


def _money(amount: float) -> str:
    return f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _price(it: dict) -> str:
    gross = _number(it.get("rentGross"))
    if gross is not None:
        return f"{_money(gross)} € warm"
    net = _text(it.get("rentNet"))
    return f"{net} € kalt" if net else ""


def _location(it: dict) -> str:
    addr = it.get("address") if isinstance(it.get("address"), dict) else {}
    street = " ".join(p for p in (_text(addr.get("street")), _text(addr.get("number"))) if p)
    street_zip = ", ".join(p for p in (street, _text(addr.get("zipCode"))) if p)
    return " – ".join(p for p in (_text(addr.get("district")), street_zip) if p)


def _description(it: dict) -> str:
    company = it.get("company")
    wbs = _wbs_value(it.get("details"))
    parts = [
        _text(company.get("name")) if isinstance(company, dict) else "",
        f"{_text(it.get('rooms'))} Zimmer" if _text(it.get("rooms")) else "",
        f"{_text(it.get('area'))} m²" if _text(it.get("area")) else "",
        f"Kaltmiete {_text(it.get('rentNet'))} €" if _text(it.get("rentNet")) else "",
        f"Nebenkosten {_text(it.get('extraCosts'))} €" if _text(it.get("extraCosts")) else "",
        f"WBS {wbs}" if wbs else "",
        f"Bezug ab {_text(it.get('occupationDate'))}" if _text(it.get("occupationDate")) else "",
    ]
    return " · ".join(p for p in parts if p)


def _to_listing(it: dict, search_name: str) -> dict:
    image = _text(it.get("imagePath"))
    return {
        "id": f"{PREFIX}{it['id']}",
        "source": NAME,
        "title": _text(it.get("title")) or "–",
        "price": _price(it),
        "location": _location(it),
        "description": _description(it),
        "url": it["deeplink"].strip(),
        "image": IMAGE_BASE + image.lstrip("/") if image else "",
        "search_name": search_name,
    }


def _passes_filters(it: dict, search: dict) -> bool:
    """Nicht lesbare Felder behalten das Inserat (lieber zu viel als verpasst)."""
    bezirke = [_text(b).lower() for b in search.get("bezirke") or []]
    addr = it.get("address") if isinstance(it.get("address"), dict) else {}
    district = _text(addr.get("district")).lower()
    if bezirke and district and district not in bezirke:
        return False

    rooms = _number(it.get("rooms"))
    if rooms is not None:
        low, high = _number(search.get("zimmer_von")), _number(search.get("zimmer_bis"))
        if (low is not None and rooms < low) or (high is not None and rooms > high):
            return False

    gross, limit = _number(it.get("rentGross")), _number(search.get("gesamtmiete_bis"))
    if gross is not None and limit is not None and gross > limit:
        return False

    wanted, wbs = search.get("wbs"), _wbs_value(it.get("details"))
    if wanted in ("ja", "nein") and wbs:
        needed = wbs.lower() != "nicht erforderlich"
        if needed != (wanted == "ja"):
            return False
    return True


def parse_page(text: str, search: dict) -> Page:
    """Liest eine Ergebnisseite. Wirft nie."""
    page = Page()
    candidates = []
    try:
        for raw in _SNAPSHOT_RE.findall(text or ""):
            data = _snapshot_data(raw)
            if data is None:
                continue
            ids, per_page = data.get("itemIds"), data.get("itemsPerPage")
            if (isinstance(ids, list) and isinstance(per_page, (int, float))
                    and not isinstance(per_page, bool) and per_page > 0):
                page.item_ids = [i for i in ids if isinstance(i, int)]
                page.per_page = int(per_page)
                continue
            it = data.get("item")
            if isinstance(it, list) and len(it) == 1:
                it = it[0]
            if isinstance(it, dict) and "deeplink" in it:
                page.raw_count += 1
                link = it.get("deeplink")
                if (it.get("id") is None or not isinstance(link, str)
                        or not link.strip().lower().startswith(("http://", "https://"))):
                    log.warning(f"[{NAME}] Wohnung ohne ID oder Link übersprungen: "
                                f"id={it.get('id')!r} objectId={it.get('objectId')!r} title={it.get('title')!r}")
                    continue
                page.readable += 1
                page.seen_ids.add(f"{PREFIX}{it['id']}")
                candidates.append(it)

        name = search.get("name", "")
        listings = []
        for it in candidates:
            try:
                if _passes_filters(it, search):
                    listings.append(_to_listing(it, name))
            except Exception as e:
                log.warning(f"[{NAME}] Wohnung {it.get('id')!r} nicht lesbar: {e}")
        # Standard dieser Quelle: keine Ausschlüsse (nur Angebote, keine Gesuche;
        # der gemeinsame Titel-Standard träfe sonst "Nachmieter gesucht").
        page.listings = filters.apply_keyword_filter(listings, {
            "exclude_keywords": search.get("exclude_keywords", []),
            "exclude_title_keywords": search.get("exclude_title_keywords", []),
        }, label=NAME)
    except Exception as e:
        log.warning(f"[{NAME}] Seite nicht lesbar: {e}")
    return page


def page_ok(page: Page, page_no: int, total: int | None = None,
            per_page: int | None = None) -> bool:
    """Seite plausibel? Listen-Snapshot da, erwartete Anzahl Wohnungen stimmt
    und nicht alle vorhandenen Wohnungen unlesbar. total/per_page stammen beim
    Blättern von Seite 1; sonst gelten die Werte dieser Seite."""
    if page.item_ids is None or page.per_page is None:
        return False
    total = len(page.item_ids) if total is None else total
    per_page = page.per_page if per_page is None else per_page
    expected = min(per_page, max(0, total - (page_no - 1) * per_page))
    return page.raw_count == expected and not (page.raw_count > 0 and page.readable == 0)


def parse(text: str, search: dict) -> tuple[list, int, bool]:
    """Dreiergruppe der gemeinsamen Schnittstelle; wertet text als Seite 1."""
    page = parse_page(text, search)
    return page.listings, page.raw_count, page_ok(page, 1)


# --- Abruf ------------------------------------------------------------------
# Der Finder zeigt den Bestand seitenweise, neueste zuerst. Einmal am Tag
# werden alle Seiten gelesen (voller Lauf) und die Treffer gemerkt; sonst nur
# die ersten Seiten. Eine Wohnung, die aus der ID-Liste verschwindet, gilt als
# entfernt (present_ids); der Zustand lebt nur im Speicher.

_state: dict[str, dict] = {}


def reset_state() -> None:
    _state.clear()


def _state_for(search: dict) -> dict:
    key = json.dumps(search, sort_keys=True, ensure_ascii=False)
    name = search.get("name")
    for old in [k for k in _state if k != key and json.loads(k).get("name") == name]:
        del _state[old]   # geänderte Suche: alten Zustand verwerfen
    return _state.setdefault(key, {
        "full_day": None, "matched": None, "full_failed_at": None,
        "full_failures": 0, "full_error": None})


def _full_run_due(st: dict, now: datetime) -> bool:
    if st["full_day"] == now.date():
        return False
    failed = st["full_failed_at"]
    return failed is None or (now - failed).total_seconds() >= FULL_RETRY_SECONDS


def _get_page(n: int, search: dict) -> tuple[requests.Response, Page]:
    resp = requests.get(URL, params={"page": n}, headers=HEADERS, timeout=(10, 30))
    page = parse_page(resp.text, search) if resp.status_code == 200 else Page()
    return resp, page


def _present_ids(st: dict, first: Page) -> set[str]:
    listed = {f"{PREFIX}{i}" for i in first.item_ids}
    if st["matched"] is None:
        return listed   # noch kein voller Lauf: im Zweifel alle
    # Nicht kürzen: veraltete Ids schaden nicht (jeder Lauf schneidet neu, der volle baut neu auf);
    # eine einmalig lückenhafte Id-Liste darf die gemerkten Treffer nicht dauerhaft verkleinern.
    return st["matched"] & listed


def _run(search: dict, st: dict, full: bool, now: datetime) -> FetchResult:
    name = search.get("name")
    started = _monotonic()
    resp, first = _get_page(1, search)
    if resp.status_code != 200:
        return FetchResult.failed(f"HTTP {resp.status_code} auf Seite 1", http_status=resp.status_code)
    if not page_ok(first, 1):
        return FetchResult([], 0, 200, False)
    total, per_page = len(first.item_ids), first.per_page
    pages = max(1, math.ceil(total / per_page))
    if full and pages > MAX_PAGES:
        return FetchResult.failed(f"{pages} Seiten, Sicherheitsgrenze {MAX_PAGES} überschritten")
    pages = pages if full else min(PAGES_PER_CYCLE, pages)

    results = [first]
    for n in range(2, pages + 1):
        if full and _monotonic() - started > FULL_RUN_BUDGET_SECONDS:
            return FetchResult.failed(f"voller Lauf zu langsam (Zeitgrenze {FULL_RUN_BUDGET_SECONDS} s), "
                                      f"abgebrochen vor Seite {n} von {pages}")
        if full and n % PROGRESS_EVERY == 0:
            log.info(f"[{NAME}] [{name}] voller Lauf: Seite {n}/{pages}")
        _sleep(random.uniform(1, 2))
        resp, nxt = _get_page(n, search)
        if resp.status_code != 200:
            return FetchResult.failed(f"HTTP {resp.status_code} auf Seite {n}", http_status=resp.status_code)
        if not page_ok(nxt, n, total, per_page):
            return FetchResult([], 0, 200, False)
        results.append(nxt)

    listings, listed_ids = [], set()
    for pg in results:   # Wohnung kann beim Blättern verrutschen: erstes Vorkommen gewinnt
        for l in pg.listings:
            if l["id"] not in listed_ids:
                listed_ids.add(l["id"])
                listings.append(l)
    raw = sum(pg.raw_count for pg in results)
    ids = {l["id"] for l in listings}
    if full:
        # Was der Lauf nie gesehen hat (beim Blättern verrutscht), gilt als vorhanden.
        seen = set().union(*(pg.seen_ids for pg in results))
        unseen = {f"{PREFIX}{i}" for i in first.item_ids} - seen
        st["full_day"], st["full_failed_at"], st["matched"] = now.date(), None, ids | unseen
        st["full_failures"], st["full_error"] = 0, None
    elif st["matched"] is not None:
        st["matched"] |= ids
    present = _present_ids(st, first)
    note = f" (voller Lauf, {pages} Seiten)" if full else ""
    log.info(f"[{NAME}] [{name}] {len(listings)}/{raw} Inserate nach Filtern{note}")
    if full:
        notice = ""   # voller Lauf geglückt: Abgleich in Ordnung
    elif st["full_failures"] >= FULL_FAILURES_BEFORE_NOTICE:
        notice = (f"Voller Lauf {st['full_failures']}-mal in Folge gescheitert, "
                  f"zuletzt: {st['full_error']}")
    else:
        notice = None
    return FetchResult(listings, raw, 200, True, present_ids=present, notice=notice)


def fetch(search: dict) -> FetchResult:
    """Ruft eine Suche ab (je nach Zustand voller oder normaler Lauf). Wirft nie."""
    st, full, now = None, False, _now()
    try:
        st = _state_for(search)
        full = _full_run_due(st, now)
        result = _run(search, st, full, now)
    except Exception as e:
        result = FetchResult.failed(f"{type(e).__name__}: {e}")
    if result.outcome != "ok":
        log.warning(f"[{NAME}] [{search.get('name')}] Abruf fehlgeschlagen: "
                    f"{result.error or 'Seite nicht lesbar'}")
        if full and st is not None:
            st["full_failed_at"] = now
            st["full_failures"] += 1
            st["full_error"] = result.error or "Seite nicht lesbar"
    return result
