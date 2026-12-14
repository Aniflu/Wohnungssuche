"""Abgleich-Schlüssel: dieselbe Wohnung aus zwei Quellen soll einmal erscheinen.
Nur bei Gewobag und HOWOGE steckt die Objektnummer verlässlich im letzten
Pfadsegment der URL; alles andere bleibt bei seiner eigenen ID."""
from urllib.parse import urlsplit

ABGLEICH_DOMAINS = {"gewobag.de", "howoge.de"}


def match_key(listing_id: str, url: str) -> str:
    """Wirft nie: bei jeder Unklarheit ist die ID der Schlüssel."""
    try:
        parts = urlsplit(url or "")
        domain = (parts.hostname or "").lower()
        if domain.startswith("www."):
            domain = domain[4:]
        if domain not in ABGLEICH_DOMAINS:
            return listing_id
        segments = [s for s in parts.path.split("/") if s]
        if not segments:
            return listing_id
        last = segments[-1].lower()
        if last.endswith(".html"):
            last = last[:-5]
        # Objektnummern enthalten Ziffern; sonst ist es eine allgemeine Anbieterseite.
        return f"{domain}/{last}" if any(c.isdigit() for c in last) else listing_id
    except Exception:
        return listing_id
