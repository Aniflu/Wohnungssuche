"""Quelle gewobag.de (Wohnungsangebote). Gesamtbestand: die Suche zeigt (über
alle Seiten) alle aktuellen Angebote, Fehlendes gilt daher als entfernt.

gewobag.de liefert serverseitig gerendertes HTML (WordPress) ohne erkennbaren
Bot-Schutz. Trotzdem wird wie bei Kleinanzeigen pro Request frisch verbunden
(requests.get, keine Session)."""

import logging
import time
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup

from collector.sources.base import FetchResult

log = logging.getLogger(__name__)

NAME = "gewobag"
INVENTORY_MODE = "complete"

BASE_URL = "https://www.gewobag.de/fuer-mietinteressentinnen/mietangebote/wohnung/"
MAX_PAGES = 10
# Das Filterformular steht auf jeder Ergebnisseite (auch ohne Treffer), nicht
# aber auf Fremdseiten wie der Startseite – so ist "0 Treffer" von "kaputte
# Antwort" unterscheidbar.
PAGE_MARKER = "form.rental-form"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de,en-US;q=0.7,en;q=0.3",
    "DNT": "1",
    "Connection": "keep-alive",
}


def build_url(search: dict) -> str:
    """Baut die Gewobag-Such-URL mit Bezirks-/Zimmer-/Preis-/Flächenfiltern."""
    params = []

    for typ in search.get("objekttyp", ["wohnung"]):
        params.append(("objekttyp[]", typ))
    for bezirk in search.get("bezirke", []):
        params.append(("bezirke_filter[]", bezirk))

    for field in (
        "zimmer_von", "zimmer_bis",
        "gesamtmiete_von", "gesamtmiete_bis",
        "gesamtflaeche_von", "gesamtflaeche_bis",
    ):
        value = search.get(field)
        if value not in (None, ""):
            params.append((field, value))

    return f"{BASE_URL}?{urlencode(params, doseq=True)}"


def _parse_cards(soup: BeautifulSoup, search_name: str) -> tuple[list, int]:
    """Liest die Karten. Gibt (Inserate, Anzahl Karten auf der Seite) zurück."""
    results = []
    articles = soup.select("article.gw-offer")
    unreadable = 0

    for art in articles:
        try:
            link_el = art.select_one("a.read-more-link[href]")
            href = link_el.get("href", "") if link_el else ""
            if not href:
                raise ValueError("Link fehlt")

            slug = href.rstrip("/").rsplit("/", 1)[-1]

            title_el = art.select_one(".angebot-title")
            title = title_el.get_text(strip=True) if title_el else "–"

            region_el = art.select_one(".angebot-region td")
            region = region_el.get_text(strip=True) if region_el else ""
            address_el = art.select_one(".angebot-address address")
            address = address_el.get_text(strip=True) if address_el else ""
            location = " – ".join(p for p in (region, address) if p)

            price_el = art.select_one(".angebot-kosten td")
            price = price_el.get_text(strip=True) if price_el else ""

            desc_parts = []
            area_el = art.select_one(".angebot-area td")
            if area_el:
                desc_parts.append(" ".join(area_el.get_text().split()))
            avail_el = art.select_one(".availability td")
            if avail_el:
                desc_parts.append(f"Frei ab {avail_el.get_text(strip=True)}")
            characteristics = [
                li.get_text(strip=True)
                for li in art.select(".angebot-characteristics li")
            ]
            if characteristics:
                desc_parts.append(", ".join(characteristics))
            description = " | ".join(desc_parts)

            img_el = art.select_one("img.swiper__image[src]")
            img = img_el.get("src", "") if img_el else ""

            results.append({
                "id": f"gewobag-{slug}",
                "source": "gewobag",
                "title": title,
                "price": price,
                "location": location,
                "description": description,
                "url": href,
                "image": img,
                "search_name": search_name,
            })

        except Exception as e:
            unreadable += 1
            log.debug(f"[{NAME}] Karte nicht lesbar: {e}")
            continue

    if unreadable:
        log.warning(f"[{NAME}] {unreadable} Karten nicht lesbar")
    return results, len(articles)


def _is_excluded(listing: dict, keywords: list) -> bool:
    text = f"{listing.get('title', '')} {listing.get('description', '')}".lower()
    return any(kw.lower() in text for kw in keywords)


def _parse_page(text: str, search: dict) -> tuple[list, int, bool, str]:
    """Wie parse(), liefert zusätzlich den Link zur nächsten Seite ("" wenn keiner)."""
    soup = BeautifulSoup(text, "html.parser")
    if soup.select_one(PAGE_MARKER) is None:
        return [], 0, False, ""
    listings, card_count = _parse_cards(soup, search.get("name", ""))
    raw_count = len(listings)
    if card_count and not listings:
        log.warning(f"[{NAME}] {card_count} Karten, aber keine lesbar – Formatwechsel?")
        return [], 0, False, ""

    exclude_keywords = search.get("exclude_keywords", [])
    if exclude_keywords:
        listings = [l for l in listings if not _is_excluded(l, exclude_keywords)]

    next_el = soup.select_one("a.next.page-numbers[href]")
    return listings, raw_count, True, (next_el.get("href", "") if next_el else "")


def parse(text: str, search: dict) -> tuple[list, int, bool]:
    """Liest EINE Ergebnisseite. Gibt (Inserate nach Stichwortfilter, Rohanzahl
    vor dem Filter, page_ok) zurück. page_ok heißt: das Filterformular ist da –
    eine Seite ohne Treffer ist also in Ordnung, eine Fremdseite nicht."""
    listings, raw_count, page_ok, _ = _parse_page(text, search)
    return listings, raw_count, page_ok


def fetch(search: dict) -> FetchResult:
    """Ruft eine Suche über alle Seiten ab. Wirft nie: jeder Fehler wird zum
    FetchResult. Ein Fehler auf irgendeiner Seite macht das ganze Ergebnis zum
    Fehler – ein Teilbestand darf nie als vollständiger Lauf zählen."""
    name = search.get("name")
    try:
        url = build_url(search)
        log.info(f"[{NAME}] [{name}] Abrufe URL: {url}")

        all_listings = []
        total_raw = 0
        page_ok = True
        for page_num in range(1, MAX_PAGES + 1):
            resp = requests.get(url, headers=HEADERS, timeout=20)
            if resp.status_code != 200:
                log.warning(f"[{NAME}] [{name}] HTTP {resp.status_code} auf Seite {page_num}")
                return FetchResult.failed(f"HTTP {resp.status_code}", http_status=resp.status_code)

            listings, raw_count, ok, next_url = _parse_page(resp.text, search)
            if not ok:
                log.warning(
                    f"[{NAME}] [{name}] Seite {page_num} ohne Filterformular "
                    f"({len(resp.text)} Zeichen) – Seitenlayout geändert?"
                )
                page_ok = False
                break
            all_listings.extend(listings)
            total_raw += raw_count

            if raw_count == 0 or not next_url:
                break
            if page_num == MAX_PAGES:
                log.warning(
                    f"[{NAME}] [{name}] mehr als {MAX_PAGES} Seiten – "
                    "Liste abgeschnitten, Lauf gilt nicht als vollständig"
                )
                page_ok = False
                break
            url = next_url
            time.sleep(2)

        log.info(f"[{NAME}] [{name}] {len(all_listings)}/{total_raw} Inserate nach Filtern")
        return FetchResult(all_listings, total_raw, 200, page_ok)
    except Exception as e:
        log.warning(f"[{NAME}] [{name}] Abruf fehlgeschlagen: {e}")
        return FetchResult.failed(f"{type(e).__name__}: {e}")


def check_alive(listing: dict) -> str:
    """Prüft, ob ein Gewobag-Inserat noch online ist. Rückgabe: "alive",
    "gone" oder "unknown". Entfernte Angebote antworten mit 404; `angebot-image`
    steht nur auf der Einzelseite, nicht in der Suche. Alles andere (andere
    Status, Fehler, Seite ohne Merkmal) ist "unknown" – nie als weg werten."""
    try:
        resp = requests.get(listing["url"], headers=HEADERS, timeout=20)
        if resp.status_code == 404:
            return "gone"
        if resp.status_code == 200 and 'class="angebot-image"' in resp.text:
            return "alive"
        return "unknown"
    except Exception as e:
        log.debug(f"[{NAME}] Unklar bei {listing.get('url')}: {e}")
        return "unknown"
