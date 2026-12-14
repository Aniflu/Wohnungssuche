"""Quelle kleinanzeigen.de (Wohnung mieten). Teilergebnis: eine Suche zeigt nur
einen Ausschnitt des Bestands, fehlende Inserate gelten nicht als entfernt."""

import logging
import re

import requests
from bs4 import BeautifulSoup

from collector.filters import apply_keyword_filter
from collector.sources.base import FetchResult

log = logging.getLogger(__name__)

NAME = "kleinanzeigen"
INVENTORY_MODE = "partial"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de,en-US;q=0.7,en;q=0.3",
    # Kein eigener Accept-Encoding-Header: "br" (Brotli) kann requests ohne
    # Zusatzpaket nicht entpacken – kleinanzeigen lieferte es trotzdem aus,
    # der Parser bekam Datensalat und fand monatelang lautlos 0 Inserate.
    # requests setzt selbst nur die Kodierungen, die es auch entpacken kann.
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}


def build_url(search: dict) -> str:
    """Baut die Kleinanzeigen-Such-URL zusammen.
    Unterstützt zwei Formate:
    - Neu (bevorzugt): postal_code + location_id + category_id + radius_km
      → /s-wohnung-mieten/{plz}/c{cat}l{loc}r{radius}+wohnung_mieten.zimmer_d:X%2CY
    - Alt: city_id
      → /s-wohnung-mieten/{city_id}/anzeige:angebote/preis:X:Y/zimmer:X:Y
    """
    base = "https://www.kleinanzeigen.de/s-wohnung-mieten"

    if not search.get("location_id") and not search.get("city_id"):
        raise ValueError("Suche braucht location_id oder city_id")

    if search.get("location_id"):
        plz = search.get("postal_code", "")
        cat = search.get("category_id", "203")
        loc = search["location_id"]
        rad = search.get("radius_km", 5)
        loc_seg = f"c{cat}l{loc}r{rad}"

        if search.get("min_rooms") or search.get("max_rooms"):
            lo = int(search.get("min_rooms", 1))
            hi = int(search.get("max_rooms", lo))
            loc_seg += f"+wohnung_mieten.zimmer_d:{lo}%2C{hi}"

        if search.get("no_swap", False):
            loc_seg += "+wohnung_mieten.swap_s:nein"

        url = f"{base}/{plz}/{loc_seg}"
    else:
        # Altes Format mit city_id
        parts = [base]
        if search.get("city_id"):
            parts.append(search["city_id"])
        parts.append("anzeige:angebote")
        url = "/".join(parts)

        params = []
        if search.get("min_price") or search.get("max_price"):
            lo = search.get("min_price", "")
            hi = search.get("max_price", "")
            params.append(f"preis:{lo}:{hi}")
        if search.get("min_rooms") or search.get("max_rooms"):
            lo = search.get("min_rooms", "")
            hi = search.get("max_rooms", "")
            params.append(f"zimmer:{lo}:{hi}")
        if params:
            url += "/" + "/".join(params)

    return url


def _parse_cards(html: str, search_name: str) -> list:
    """Liest die Karten der Suchergebnisseite (inkl. Dedup doppelter Anzeigen)."""
    soup = BeautifulSoup(html, "html.parser")
    results = []
    seen_ids = set()

    # Seit dem Redesign (ca. 2026-09-01) sind die Karten <article data-adid=…>
    # mit reinen Tailwind-Utility-Klassen – die alten "aditem"-Klassen gibt es
    # nicht mehr. Deshalb wird über die Struktur geparst (h3, erster Absatz,
    # Absatz mit "€", Span mit PLZ) statt über Klassennamen; die alten
    # Selektoren bleiben nur als Fallback.
    articles = (
        soup.select("article[data-adid]")
        or soup.select("article.aditem")
        or soup.select("li[data-adid]")
    )

    for art in articles:
        try:
            ad_id = (
                art.get("data-adid") or
                art.select_one("[data-adid]") and art.select_one("[data-adid]").get("data-adid") or
                ""
            )
            if not ad_id:
                link_el = art.select_one("a[href*='/s-anzeige/']")
                if link_el:
                    href = link_el.get("href", "")
                    parts = [p for p in href.split("/") if p.isdigit()]
                    ad_id = parts[-1] if parts else ""

            if not ad_id:
                continue

            # Hervorgehobene ("TOP") Anzeigen stehen doppelt in der Trefferliste.
            # Ohne Dedup würde der Store denselben Fund zweimal sehen.
            if str(ad_id) in seen_ids:
                continue
            seen_ids.add(str(ad_id))

            heading_el = art.select_one("h3, h2")
            title_el = heading_el or art.select_one(".ellipsis, .aditem-title")
            title = title_el.get_text(strip=True) if title_el else "–"

            # Nur ein Absatz, der *ausschließlich* aus einem Preis besteht –
            # "€" kommt auch im Beschreibungstext vor ("Warmmiete 2.220 €").
            price_el = (
                next(
                    (p for p in art.find_all("p")
                     if re.fullmatch(r"[\d.,]+\s*€(\s*VB)?", p.get_text(strip=True))),
                    None,
                )
                or art.select_one(".aditem-main--middle--price-shipping--price, p.aditem-main--middle--price")
            )
            price_raw = price_el.get_text(strip=True) if price_el else ""

            plz_span = next(
                (s for s in art.find_all("span") if re.match(r"\d{5}\b", s.get_text(strip=True))),
                None,
            )
            loc_el = (plz_span.parent if plz_span else None) or art.select_one(".aditem-main--top--left, .aditem-location")
            location = " ".join(loc_el.get_text(" ").split()) if loc_el else ""

            desc_el = (
                (heading_el.find_next_sibling("p") if heading_el else None)
                or art.select_one(".aditem-main--middle--description")
            )
            description = desc_el.get_text(strip=True) if desc_el else ""

            link_el = art.select_one("a[href*='/s-anzeige/']") or art.select_one("a.ellipsis")
            href = art.get("data-href") or (link_el.get("href", "") if link_el else "")
            url = f"https://www.kleinanzeigen.de{href}" if href.startswith("/") else href

            img_el = art.select_one("img[src]")
            img = img_el.get("src", "") if img_el else ""

            results.append({
                "id": f"kleinanzeigen-{ad_id}",
                "source": "kleinanzeigen",
                "title": title,
                "price": price_raw,
                "location": location,
                "description": description,
                "url": url,
                "image": img,
                "search_name": search_name,
            })

        except Exception as e:
            log.debug(f"[{NAME}] Fehler beim Parsen eines Inserats: {e}")
            continue

    return results


def _extract_km(loc: str) -> float:
    m = re.search(r"\((?:ca\.\s*)?(\d+(?:[.,]\d+)?)\s*km\)", loc)
    return float(m.group(1).replace(",", ".")) if m else float("inf")


def parse(text: str, search: dict) -> tuple[list, int, bool]:
    """Gibt (Inserate nach Stichwort- und Distanzfilter, Rohanzahl vor den
    Filtern, page_ok) zurück. Eine Seite ohne einen einzigen Treffer gilt als
    nicht ok: in Berlin ist das praktisch immer ein Defekt (Layout geändert,
    Bot-Schutz, unlesbare Antwort), nicht "gerade nichts Neues"."""
    listings = _parse_cards(text, search.get("name", ""))
    raw_count = len(listings)

    listings = apply_keyword_filter(listings, search, label=NAME)
    max_km = search.get("max_distance_km")
    if max_km is not None:
        listings = [l for l in listings if _extract_km(l.get("location", "")) <= max_km]
    return listings, raw_count, raw_count > 0


def fetch(search: dict) -> FetchResult:
    """Ruft eine Suche ab. Wirft nie: jeder Fehler wird zum FetchResult."""
    try:
        url = build_url(search)
        log.info(f"[{NAME}] [{search.get('name')}] Abrufe URL: {url}")
        # Bewusst eine frische Verbindung pro Request (requests.get, keine
        # Session): kleinanzeigen.de (Akamai Bot-Schutz) liefert bei einer
        # wiederverwendeten Session ab dem zweiten Request zuverlässig 0
        # Treffer (200 OK, aber ohne Inserate), da das gesetzte _abck-Cookie
        # ohne echte Browser-JS-Ausführung als Bot markiert wird.
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            log.warning(f"[{NAME}] [{search.get('name')}] HTTP {resp.status_code}")
            return FetchResult.failed(f"HTTP {resp.status_code}", http_status=resp.status_code)
        listings, raw_count, page_ok = parse(resp.text, search)
        if not page_ok:
            log.warning(
                f"[{NAME}] [{search.get('name')}] 0 Inserate aus der Antwort gelesen "
                f"(HTTP {resp.status_code}, {len(resp.text)} Zeichen) – "
                f"Seitenlayout geändert oder Bot-Schutz?"
            )
        log.info(f"[{NAME}] [{search.get('name')}] {len(listings)}/{raw_count} Inserate nach Filtern")
        return FetchResult(listings, raw_count, resp.status_code, page_ok)
    except Exception as e:
        log.warning(f"[{NAME}] [{search.get('name')}] Abruf fehlgeschlagen: {e}")
        return FetchResult.failed(f"{type(e).__name__}: {e}")


def check_alive(listing: dict) -> str:
    """Prüft, ob eine Kleinanzeigen-Anzeige noch aktiv ist.

    Rückgabe: "alive", "gone" oder "unknown" (bei Netzwerkfehlern –
    wird nie als gelöscht gewertet, um Fehlalarme durch temporäre
    Verbindungsprobleme auszuschließen).

    Erkennung: aktive Anzeigen laden direkt (ohne Redirect) und enthalten
    `window.pageType = 'VIP'`. Gelöschte/abgelaufene/deaktivierte Anzeigen
    leiten Kleinanzeigen.de dagegen automatisch auf eine Kategorie- oder
    Startseite um (pageType 'ResultsBrowse'/'Homepage', kein VIP) – das
    ist ein stabileres Signal als deutsche Textphrasen, die je nach
    A/B-Test oder Redesign wechseln können.
    """
    url = listing["url"]
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "de,en-US;q=0.7,en;q=0.3",
        "DNT": "1",
        "Connection": "keep-alive",
    }
    try:
        # Frische Session aus demselben Grund wie in fetch().
        resp = requests.get(url, headers=headers, timeout=20, allow_redirects=True)
    except requests.exceptions.RequestException as e:
        log.debug(f"[{NAME}] Unklar (Netzwerkfehler) bei {url}: {e}")
        return "unknown"

    if resp.status_code == 404:
        return "gone"
    if resp.status_code != 200:
        log.debug(f"[{NAME}] Unklar (HTTP {resp.status_code}) bei {url}")
        return "unknown"

    is_vip = "pagetype = 'vip'" in resp.text.lower() or 'pagetype = "vip"' in resp.text.lower()
    if is_vip and not resp.history:
        return "alive"
    if resp.history and not is_vip:
        return "gone"

    log.debug(f"[{NAME}] Unklar (kein eindeutiges Signal) bei {url}")
    return "unknown"
