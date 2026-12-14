"""Quelle deutsche-wohnen.com (gleiche Konzern-API wie Vonovia, anderer
Datensatz). Gesamtbestand Berlin; Filter lokal, siehe vonovia_api."""

from collector.sources import vonovia_api
from collector.sources.base import FetchResult

NAME = "deutschewohnen"
INVENTORY_MODE = "complete"

BRAND = vonovia_api.Brand(
    name=NAME,
    origin="https://www.deutsche-wohnen.com",
    list_path="/api/deuwo-real-estate/list",
    data_set="deuwo",
    extra_params="&dataSet=deuwo",
    detail_base="https://www.deutsche-wohnen.com/mieten/mietangebote",
)


def parse(text: str, search: dict) -> tuple[list, int, bool]:
    listings, _present, raw_count, page_ok, _count, _n = vonovia_api.parse_page(text, BRAND, search)
    return listings, raw_count, page_ok


def fetch(search: dict) -> FetchResult:
    return vonovia_api.fetch_brand(BRAND, search)
