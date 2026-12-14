"""Gemeinsame Schnittstelle aller Quellen.

Jedes Quellen-Modul stellt bereit:
  NAME            Quellenname, z. B. "kleinanzeigen"
  INVENTORY_MODE  "complete" (Ergebnis zeigt den ganzen Bestand) oder
                  "partial" (nur ein Ausschnitt, Fehlendes heißt nicht "weg")
  parse(text, search) -> (listings nach eigenen Filtern, raw_count, page_ok)
  fetch(search) -> FetchResult  (wirft nie)
"""

from dataclasses import dataclass


@dataclass
class FetchResult:
    listings: list
    raw_count: int
    http_status: int | None
    page_ok: bool
    error: str | None = None
    # Alle IDs, die die Quelle als vorhanden meldet, auch ohne sie geholt zu haben.
    # None = nur die geholten listings zählen.
    present_ids: set[str] | None = None
    # Hinweis zum Bestandsabgleich: None = nichts zu melden, Text = Abgleich
    # gestört, "" = ausdrücklich in Ordnung.
    notice: str | None = None

    @property
    def outcome(self) -> str:
        if self.error:
            return "error"
        if self.http_status == 200 and self.page_ok:
            return "ok"
        return "suspect"

    @classmethod
    def failed(cls, error: str, http_status: int | None = None) -> "FetchResult":
        return cls([], 0, http_status, False, error)
