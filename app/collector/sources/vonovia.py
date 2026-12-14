"""Quelle vonovia.de (Konzern-API, JSON). Gesamtbestand Berlin; Filter nach
Postleitzahl und Zimmern lokal, siehe vonovia_api."""

from collector.sources import vonovia_api
from collector.sources.base import FetchResult

NAME = "vonovia"
INVENTORY_MODE = "complete"

BRAND = vonovia_api.Brand(
    name=NAME,
    origin="https://www.vonovia.de",
    list_path="/api/real-estate/list",
    data_set="vonovia",
    extra_params="&locationDisplay=Berlin&lift=0&parking=0&cellar=0&garden=0",
    detail_base="https://www.vonovia.de/zuhause-finden/immobilien",
)


def parse(text: str, search: dict) -> tuple[list, int, bool]:
    listings, _present, raw_count, page_ok, _count, _n = vonovia_api.parse_page(text, BRAND, search)
    return listings, raw_count, page_ok


def fetch(search: dict) -> FetchResult:
    return vonovia_api.fetch_brand(BRAND, search)
