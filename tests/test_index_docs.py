"""Offline tests for scripts/index_docs.py. Uses tmp_path only: no API calls, no network."""

import json
import shutil
from pathlib import Path

import pytest
from pypdf import PdfWriter

from scripts.index_docs import DEFAULT_CATALOG_PATH, DEFAULT_DATA_DIR, build_catalog, build_entry, main

# Sample Markdown text for a safety doc; includes engineering symbols (Ω, µ, °)
# so tests can verify that UTF-8 characters are saved properly without escaping.
SAFETY_MD = "# Smoke SOP\n\nUse a 4.7 kΩ pull-up, a 100 µF capacitor, and stop above 85 °C.\n"

# Sample Markdown text for a playbook doc with a standard H1 title.
PLAYBOOK_MD = "# Rail Bring-up\n\nMeasure 3.3 V at the test point.\n"

# Creates a real PDF file on disk with a given number of blank pages and optional password.
def write_pdf(path: Path, pages: int = 1, password: str | None = None) -> None:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=72, height=72)
    if password is not None:
        writer.encrypt(password, algorithm="RC4-128")  # RC4 needs no extra dependency
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        writer.write(f)

# Writes UTF-8 text with Unix newlines to a file, creating parent folders if needed.
def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")

# Pytest fixture that builds a fresh, isolated mini knowledge base in a temp folder for each test.
@pytest.fixture
def kb(tmp_path: Path) -> dict[str, Path]:
    """A small knowledge base: 1 safety doc, 1 playbook, 1 small PDF, and unrelated files."""
    data = tmp_path / "data"
    write_text(data / "safety" / "smoke.md", SAFETY_MD)
    write_text(data / "playbooks" / "rails.md", PLAYBOOK_MD)
    write_pdf(data / "datasheets" / "LM2596.pdf", pages=3)
    write_text(data / "eval_cases.json", '[{"id": "x"}]')
    return {"root": tmp_path, "data": data, "catalog": data / "catalog.json"}


# Helper to run build_catalog on the temp knowledge base.
def run(kb: dict[str, Path]) -> dict:
    return build_catalog(kb["data"], kb["catalog"], kb["root"])


# Helper that converts the catalog's document list into a dict keyed by doc_id for easy lookup.
def by_id(catalog: dict) -> dict[str, dict]:
    return {doc["doc_id"]: doc for doc in catalog["documents"]}


# Helper that reads and parses catalog.json directly from disk.
def read_catalog(kb: dict[str, Path]) -> dict:
    with open(kb["catalog"], encoding="utf-8") as f:
        return json.load(f)


# --- indexing basics --------------------------------------------------------

#The purpose of this test is to ensure that the first time files enter the system, build_entry generates a complete 
# and valid skeleton for them — with all the data that can be automatically inferred from the file, and with 
# safe default values for the fields awaiting manual editing.
def test_indexes_markdown_and_small_pdf(kb):
    docs = by_id(run(kb))

    assert set(docs) == {"safety:smoke", "playbook:rails", "datasheet:LM2596"}

    safety = docs["safety:smoke"]
    assert safety["doc_type"] == "SAFETY_SOP"
    assert safety["title"] == "Smoke SOP"
    assert safety["relative_path"] == "data/safety/smoke.md"
    assert safety["eligible"] is True
    assert safety["ineligible_reason"] is None
    assert safety["page_count"] is None
    assert safety["part_numbers"] == []
    assert safety["manufacturer"] is None

    playbook = docs["playbook:rails"]
    assert playbook["doc_type"] == "PLAYBOOK"
    assert playbook["relative_path"] == "data/playbooks/rails.md"

    datasheet = docs["datasheet:LM2596"]
    assert datasheet["doc_type"] == "DATASHEET"
    assert datasheet["title"] == "LM2596"  # PDFs take the filename stem
    assert datasheet["relative_path"] == "data/datasheets/LM2596.pdf"
    assert datasheet["page_count"] == 3
    assert datasheet["eligible"] is True
    assert datasheet["part_numbers"] == ["LM2596"]  # new PDFs are immediately discoverable


# Verifies documents are sorted by doc_id and relative paths use forward slashes (/) even on Windows.
def test_paths_are_posix_and_documents_sorted(kb):
    catalog = run(kb)
    ids = [doc["doc_id"] for doc in catalog["documents"]]
    assert ids == sorted(ids)
    assert catalog["schema_version"] == 1
    for doc in catalog["documents"]:
        assert "\\" not in doc["relative_path"]


# Checks raw file bytes to ensure Unix LF (\n) line endings and unescaped UTF-8 symbols (kΩ, µF, °C).
def test_utf8_symbols_survive_and_file_is_written_with_lf(kb):
    # Put the symbols in the title (read from the H1) and make sure they round-trip.
    write_text(kb["data"] / "safety" / "units.md", "# 4.7 kΩ, 100 µF at 85 °C\n\nBody.\n")
    run(kb)

    raw = kb["catalog"].read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")
    assert by_id(read_catalog(kb))["safety:units"]["title"] == "4.7 kΩ, 100 µF at 85 °C"
    # ensure_ascii=False: the symbols are stored as real characters, not \uXXXX escapes.
    assert "kΩ".encode("utf-8") in raw


# Verifies that a Markdown file without an H1 heading uses its filename as the title.
def test_title_falls_back_to_stem_without_h1(kb):
    write_text(kb["data"] / "playbooks" / "no_heading.md", "Just text, no heading.\n")
    assert by_id(run(kb))["playbook:no_heading"]["title"] == "no_heading"


# Ensures stray files, unknown folders, and wrong file types in the wrong folders are ignored.
def test_ignores_unrelated_files_in_data(kb):
    write_text(kb["data"] / "notes.md", "# Stray note\n")
    write_text(kb["data"] / "other" / "extra.md", "# Other dir\n")
    write_text(kb["data"] / "playbooks" / "readme.txt", "not markdown")
    write_pdf(kb["data"] / "playbooks" / "wrong_place.pdf")

    catalog = run(kb)

    assert set(by_id(catalog)) == {"safety:smoke", "playbook:rails", "datasheet:LM2596"}
    assert "eval_cases" not in kb["catalog"].read_text(encoding="utf-8")


# Verifies that an empty data/ directory without safety/playbooks/datasheets folders does not crash.
def test_missing_subdirectories_are_fine(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    catalog = build_catalog(data, data / "catalog.json", tmp_path)
    assert catalog == {"schema_version": 1, "documents": []}


# --- PDF eligibility --------------------------------------------------------

# Checks that a 36-page PDF is marked ineligible and logs a warning to stderr.
def test_pdf_over_35_pages_is_ineligible(kb, capsys):
    write_pdf(kb["data"] / "datasheets" / "BIG.pdf", pages=36)
    doc = by_id(run(kb))["datasheet:BIG"]

    assert doc["eligible"] is False
    assert doc["ineligible_reason"] == "EXCEEDS_MAX_PAGES_35"
    assert doc["page_count"] == 36
    assert "36 pages" in capsys.readouterr().err  # a clear warning is printed


# Boundary test: verifies a PDF with exactly 35 pages is still allowed.
def test_pdf_with_exactly_35_pages_is_eligible(kb):
    write_pdf(kb["data"] / "datasheets" / "LIMIT.pdf", pages=35)
    doc = by_id(run(kb))["datasheet:LIMIT"]
    assert doc["eligible"] is True
    assert doc["page_count"] == 35


# Ensures a corrupted/fake PDF is flagged with PDF_READ_ERROR without crashing the rest of the run.
def test_corrupted_pdf_is_flagged_without_crashing(kb, capsys):
    (kb["data"] / "datasheets" / "BROKEN.pdf").write_bytes(b"this is definitely not a pdf")
    docs = by_id(run(kb))

    assert docs["datasheet:BROKEN"]["eligible"] is False
    assert docs["datasheet:BROKEN"]["ineligible_reason"] == "PDF_READ_ERROR"
    assert docs["datasheet:BROKEN"]["page_count"] is None
    assert docs["datasheet:LM2596"]["eligible"] is True  # other documents are unaffected
    assert "cannot read BROKEN.pdf" in capsys.readouterr().err


# Verifies PDFs with empty-password permission locks are still readable.
def test_pdf_encrypted_with_empty_password_is_readable(kb):
    write_pdf(kb["data"] / "datasheets" / "LOCKED.pdf", pages=2, password="")
    doc = by_id(run(kb))["datasheet:LOCKED"]
    assert doc["eligible"] is True
    assert doc["page_count"] == 2

# Verifies PDFs locked with a real password fail safely as PDF_READ_ERROR.
def test_pdf_encrypted_with_real_password_is_a_read_error(kb):
    write_pdf(kb["data"] / "datasheets" / "SECRET.pdf", pages=2, password="hunter2")
    doc = by_id(run(kb))["datasheet:SECRET"]
    assert doc["eligible"] is False
    assert doc["ineligible_reason"] == "PDF_READ_ERROR"


# Regression test: ensures uppercase .PDF filenames are handled as PDFs instead of Markdown.
def test_uppercase_pdf_extension_is_treated_as_pdf(tmp_path):
    pdf_path = tmp_path / "data" / "datasheets" / "LM7805.PDF"
    write_pdf(pdf_path, pages=2)

    entry = build_entry(pdf_path, "datasheet:LM7805", "DATASHEET", tmp_path, existing=None)

    assert entry["page_count"] == 2
    assert entry["eligible"] is True
    assert entry["title"] == "LM7805"
    assert entry["part_numbers"] == ["LM7805"]


# --- hashing, curation, orphans, determinism --------------------------------

# Checks that sha256 is a 64-char hex digest and updates when the source file changes.
def test_sha256_updates_when_content_changes(kb):
    first = by_id(run(kb))["safety:smoke"]["sha256"]
    assert len(first) == 64

    write_text(kb["data"] / "safety" / "smoke.md", SAFETY_MD + "\nAn extra line.\n")
    second = by_id(run(kb))["safety:smoke"]["sha256"]

    assert second != first


def test_manual_metadata_is_preserved_across_reruns(kb):
    run(kb)
    catalog = read_catalog(kb)
    curated = {
        "title": "Custom Title",
        "manufacturer": "Texas Instruments",
        "aliases": ["LM2596S", "LM2596-5.0"],
        "variants": ["LM2596S-ADJ"],
        "summary": "A hand-written summary.",
        "triggers": ["BURNING_OR_SMOKE"],
        "part_numbers": ["LM2596", "LM2596T"],
    }
    for doc in catalog["documents"]:
        if doc["doc_id"] == "datasheet:LM2596":
            doc.update(curated)
    kb["catalog"].write_text(json.dumps(catalog, indent=2), encoding="utf-8")

    # Change the file content so the hash must change while curated fields must not.
    write_pdf(kb["data"] / "datasheets" / "LM2596.pdf", pages=4)
    doc = by_id(run(kb))["datasheet:LM2596"]

    for name, value in curated.items():
        assert doc[name] == value, name
    assert doc["page_count"] == 4


# Ensures an intentionally cleared part_numbers list ([]) is respected and not reset to the filename.
def test_empty_curated_part_numbers_are_not_reset_to_stem(kb):
    run(kb)
    catalog = read_catalog(kb)
    for doc in catalog["documents"]:
        if doc["doc_id"] == "datasheet:LM2596":
            doc["part_numbers"] = []
    kb["catalog"].write_text(json.dumps(catalog), encoding="utf-8")

    assert by_id(run(kb))["datasheet:LM2596"]["part_numbers"] == []


# Deletes a source file from disk (.unlink()) and verifies its entry is removed and logged.
def test_orphaned_entries_are_removed(kb, capsys):
    run(kb)
    (kb["data"] / "playbooks" / "rails.md").unlink()

    docs = by_id(run(kb))

    assert "playbook:rails" not in docs
    assert set(docs) == {"safety:smoke", "datasheet:LM2596"}
    assert "playbook:rails" in capsys.readouterr().out


# Verifies deterministic output: running the indexer twice produces identical file bytes.
def test_running_twice_is_byte_for_byte_identical(kb):
    run(kb)
    first = kb["catalog"].read_bytes()
    run(kb)
    assert kb["catalog"].read_bytes() == first


# Ensures transient fields like timestamps or OpenAI file_ids never appear in catalog.json.
def test_catalog_never_contains_file_ids_or_timestamps(kb):
    catalog = run(kb)
    raw = kb["catalog"].read_text(encoding="utf-8").lower()

    assert "file_id" not in raw
    assert "generated_at" not in raw
    for doc in catalog["documents"]:
        assert not {"file_id", "generated_at", "timestamp"} & set(doc)


# Fail-closed safety test: corrupted catalog.json raises ValueError instead of being overwritten.
def test_invalid_existing_catalog_is_an_error_not_overwritten(kb):
    kb["catalog"].write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        run(kb)
    assert kb["catalog"].read_text(encoding="utf-8") == "{ not json"


# --- CLI --------------------------------------------------------------------

# Tests the CLI entry point main() with --data-dir and --catalog flags and checks stdout summary.
def test_cli_main_writes_catalog(kb, capsys):
    exit_code = main(["--data-dir", str(kb["data"]), "--catalog", str(kb["catalog"])])

    assert exit_code == 0
    assert set(by_id(read_catalog(kb))) == {"safety:smoke", "playbook:rails", "datasheet:LM2596"}
    assert "Indexed 3 documents" in capsys.readouterr().out


# --- the committed catalog --------------------------------------------------

# Copies the real project data/ folder to a temp directory, rebuilds the catalog,
# and verifies it matches the committed data/catalog.json byte-for-byte.
def test_committed_catalog_matches_disk_and_uses_canonical_safety_triggers(tmp_path):
    """Rebuild the real knowledge base in a temp copy; it must equal the committed catalog."""
    data_copy = tmp_path / "data"
    shutil.copytree(DEFAULT_DATA_DIR, data_copy)
    rebuilt_path = data_copy / "catalog.json"
    build_catalog(data_copy, rebuilt_path, tmp_path)

    assert rebuilt_path.read_bytes() == DEFAULT_CATALOG_PATH.read_bytes(), (
        "data/catalog.json is out of date: run `.venv/Scripts/python.exe -m scripts.index_docs`"
    )

    docs = by_id(json.loads(DEFAULT_CATALOG_PATH.read_text(encoding="utf-8")))
    assert docs["safety:high_voltage_and_ac_mains"]["triggers"] == ["HIGH_VOLTAGE", "AC_MAINS"]
    assert docs["safety:smoke_short_and_thermal"]["triggers"] == [
        "BURNING_OR_SMOKE",
        "SHORT_CIRCUIT",
        "THERMAL_HAZARD",
    ]
    for doc in docs.values():
        assert doc["summary"].strip(), doc["doc_id"]
        if doc["doc_type"] == "DATASHEET":
            assert doc["part_numbers"], doc["doc_id"]
            assert doc["triggers"] == [], doc["doc_id"]
        else:
            assert doc["triggers"], doc["doc_id"]
