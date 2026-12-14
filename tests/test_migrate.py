import json
import logging
from datetime import datetime

from collector.migrate import migrate_legacy
from conftest import listing

NOW = datetime(2026, 12, 14, 10)


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def entry(id, source=None, is_new=False, found_at="2026-12-01T09:00:00", **over):
    e = {"id": id, "title": "Titel", "price": "900 €", "location": "Berlin",
         "description": "d", "url": f"https://x/{id}", "image": "", "search_name": "s",
         "found_at": found_at, "is_new": is_new}
    if source:
        e["source"] = source
    e.update(over)
    return e


def by_id(store):
    return {i["id"]: i for i in store.visible_listings()}


def test_imports_both_files_and_renames_them(store, tmp_path):
    write(tmp_path / "listings.json", [entry("123"), entry("gewobag-a", "gewobag"),
                                       entry("kleinanzeigen-456", "kleinanzeigen")])
    write(tmp_path / "howoge_listings.json", [entry("howoge-7", "howoge")])
    assert migrate_legacy(store, tmp_path, NOW) == 4
    items = by_id(store)
    assert set(items) == {"kleinanzeigen-123", "gewobag-a", "kleinanzeigen-456", "howoge-7"}
    assert items["kleinanzeigen-123"]["source"] == "kleinanzeigen"
    assert items["kleinanzeigen-123"]["is_new"] is False
    assert items["kleinanzeigen-123"]["found_at"] == "2026-12-01T09:00:00"
    assert items["gewobag-a"]["source"] == "gewobag"
    assert (tmp_path / "listings.json.migrated").exists()
    assert (tmp_path / "howoge_listings.json.migrated").exists()
    assert not (tmp_path / "listings.json").exists()
    assert not (tmp_path / "howoge_listings.json").exists()


def test_new_entries_stay_new(store, tmp_path):
    write(tmp_path / "listings.json", [entry("1", is_new=True), entry("2", is_new=False)])
    migrate_legacy(store, tmp_path, NOW)
    items = by_id(store)
    assert items["kleinanzeigen-1"]["is_new"] is True
    assert items["kleinanzeigen-2"]["is_new"] is False


def test_missing_found_at_falls_back_to_now(store, tmp_path):
    write(tmp_path / "listings.json", [entry("1", found_at=None)])
    migrate_legacy(store, tmp_path, NOW)
    assert by_id(store)["kleinanzeigen-1"]["found_at"] == NOW.isoformat()


def test_runs_only_on_empty_store(store, tmp_path):
    write(tmp_path / "listings.json", [entry("1")])
    assert migrate_legacy(store, tmp_path, NOW) == 1
    write(tmp_path / "listings.json", [entry("2")])
    assert migrate_legacy(store, tmp_path, NOW) is None
    assert (tmp_path / "listings.json").exists()
    assert set(by_id(store)) == {"kleinanzeigen-1"}


def test_missing_files_are_fine(store, tmp_path):
    assert migrate_legacy(store, tmp_path, NOW) == 0


def test_corrupt_file_is_left_alone_and_other_file_still_imports(store, tmp_path, caplog):
    (tmp_path / "listings.json").write_text("{kaputt", encoding="utf-8")
    write(tmp_path / "howoge_listings.json", [entry("howoge-7", "howoge")])
    with caplog.at_level(logging.INFO):
        assert migrate_legacy(store, tmp_path, NOW) == 1
    assert (tmp_path / "listings.json").exists()
    assert not (tmp_path / "listings.json.migrated").exists()
    assert (tmp_path / "howoge_listings.json.migrated").exists()
    assert any(r.levelno == logging.ERROR and r.getMessage().startswith("[migration]")
               for r in caplog.records)


def test_file_that_is_not_a_list_is_left_alone(store, tmp_path):
    write(tmp_path / "listings.json", {"a": 1})
    assert migrate_legacy(store, tmp_path, NOW) == 0
    assert (tmp_path / "listings.json").exists()


def test_unusable_entries_are_skipped_counted_and_file_still_renamed(store, tmp_path, caplog):
    write(tmp_path / "listings.json", ["quatsch", {"title": "ohne id"}, entry("1")])
    with caplog.at_level(logging.INFO):
        assert migrate_legacy(store, tmp_path, NOW) == 1
    assert (tmp_path / "listings.json.migrated").exists()
    assert any(r.levelno == logging.WARNING and "2 Einträge übersprungen" in r.getMessage()
               for r in caplog.records)


def test_existing_migrated_file_is_overwritten(store, tmp_path):
    (tmp_path / "listings.json.migrated").write_text("alt", encoding="utf-8")
    write(tmp_path / "listings.json", [entry("1")])
    migrate_legacy(store, tmp_path, NOW)
    assert json.loads((tmp_path / "listings.json.migrated").read_text())[0]["id"] == "1"


def test_imported_kleinanzeigen_listing_is_refound_not_duplicated(store, tmp_path):
    write(tmp_path / "listings.json", [entry("123")])
    migrate_legacy(store, tmp_path, NOW)
    assert store.upsert_listings([listing(id="kleinanzeigen-123")], NOW) == 0


def test_bad_entry_does_not_stop_the_rest_of_the_file(store, tmp_path, caplog, monkeypatch):
    write(tmp_path / "listings.json", [entry("1"), entry("2"), entry("3")])
    original = store.import_listing

    def flaky(row):
        if row["id"] == "kleinanzeigen-2":
            raise RuntimeError("kaputt")
        original(row)

    monkeypatch.setattr(store, "import_listing", flaky)
    with caplog.at_level(logging.INFO):
        assert migrate_legacy(store, tmp_path, NOW) == 2
    assert set(by_id(store)) == {"kleinanzeigen-1", "kleinanzeigen-3"}
    assert (tmp_path / "listings.json.migrated").exists()
    assert any(r.levelno == logging.WARNING and "2" in r.getMessage()
               and r.getMessage().startswith("[migration]") for r in caplog.records)
    assert any("1 Einträge übersprungen" in r.getMessage() for r in caplog.records)


def test_non_string_fields_are_coerced(store, tmp_path):
    write(tmp_path / "listings.json", [entry("1", price=1200, found_at=12345)])
    assert migrate_legacy(store, tmp_path, NOW) == 1
    item = by_id(store)["kleinanzeigen-1"]
    assert item["price"] == "1200"
    assert item["found_at"] == NOW.isoformat()


def test_falsy_integer_id_is_imported(store, tmp_path):
    write(tmp_path / "listings.json", [entry(0)])
    assert migrate_legacy(store, tmp_path, NOW) == 1
    assert "kleinanzeigen-0" in by_id(store)
