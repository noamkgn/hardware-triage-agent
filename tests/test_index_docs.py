"""Offline tests for scripts/index_docs.py. Uses tmp_path only: no API calls, no network."""

import json
import shutil
from pathlib import Path

import pytest
from pypdf import PdfWriter

from scripts.index_docs import DEFAULT_CATALOG_PATH, DEFAULT_DATA_DIR, build_catalog, main

SAFETY_MD = "# Smoke SOP\n\nUse a 4.7 kΩ pull-up, a 100 µF capacitor, and stop above 85 °C.\n"
PLAYBOOK_MD = "# Rail Bring-up\n\nMeasure 3.3 V at the test point.\n"


def write_pdf(path: Path, pages: int = 1, password: str | None = None) -> None:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=72, height=72)
    if password is not None:
        writer.encrypt(password, algorithm="RC4-128")  # RC4 needs no extra dependency
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        writer.write(f)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def kb(tmp_path: Path) -> dict[str, Path]:
    """A small knowledge base: 1 safety doc, 1 playbook, 1 small PDF, and unrelated files."""
    data = tmp_path / "data"
    write_text(data / "safety" / "smoke.md", SAFETY_MD)
    write_text(data / "playbooks" / "rails.md", PLAYBOOK_MD)
    write_pdf(data / "datasheets" / "LM2596.pdf", pages=3)
    write_text(data / "eval_cases.json", '[{"id": "x"}]')
    return {"root": tmp_path, "data": data, "catalog": data / "catalog.json"}


def run(kb: dict[str, Path]) -> dict:
    return build_catalog(kb["data"], kb["catalog"], kb["root"])


def by_id(catalog: dict) -> dict[str, dict]:
    return {doc["doc_id"]: doc for doc in catalog["documents"]}


def read_catalog(kb: dict[str, Path]) -> dict:
    with open(kb["catalog"], encoding="utf-8") as f:
        return json.load(f)


# --- indexing basics --------------------------------------------------------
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


def test_paths_are_posix_and_documents_sorted(kb):
    catalog = run(kb)
    ids = [doc["doc_id"] for doc in catalog["documents"]]
    assert ids == sorted(ids)
    assert catalog["schema_version"] == 1
    for doc in catalog["documents"]:
        assert "\\" not in doc["relative_path"]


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


def test_title_falls_back_to_stem_without_h1(kb):
    write_text(kb["data"] / "playbooks" / "no_heading.md", "Just text, no heading.\n")
    assert by_id(run(kb))["playbook:no_heading"]["title"] == "no_heading"


def test_ignores_unrelated_files_in_data(kb):
    write_text(kb["data"] / "notes.md", "# Stray note\n")
    write_text(kb["data"] / "other" / "extra.md", "# Other dir\n")
    write_text(kb["data"] / "playbooks" / "readme.txt", "not markdown")
    write_pdf(kb["data"] / "playbooks" / "wrong_place.pdf")

    catalog = run(kb)

    assert set(by_id(catalog)) == {"safety:smoke", "playbook:rails", "datasheet:LM2596"}
    assert "eval_cases" not in kb["catalog"].read_text(encoding="utf-8")


def test_missing_subdirectories_are_fine(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    catalog = build_catalog(data, data / "catalog.json", tmp_path)
    assert catalog == {"schema_version": 1, "documents": []}


# --- PDF eligibility --------------------------------------------------------
def test_pdf_over_35_pages_is_ineligible(kb, capsys):
    write_pdf(kb["data"] / "datasheets" / "BIG.pdf", pages=36)
    doc = by_id(run(kb))["datasheet:BIG"]

    assert doc["eligible"] is False
    assert doc["ineligible_reason"] == "EXCEEDS_MAX_PAGES_35"
    assert doc["page_count"] == 36
    assert "36 pages" in capsys.readouterr().err  # a clear warning is printed


def test_pdf_with_exactly_35_pages_is_eligible(kb):
    write_pdf(kb["data"] / "datasheets" / "LIMIT.pdf", pages=35)
    doc = by_id(run(kb))["datasheet:LIMIT"]
    assert doc["eligible"] is True
    assert doc["page_count"] == 35


def test_corrupted_pdf_is_flagged_without_crashing(kb, capsys):
    (kb["data"] / "datasheets" / "BROKEN.pdf").write_bytes(b"this is definitely not a pdf")
    docs = by_id(run(kb))

    assert docs["datasheet:BROKEN"]["eligible"] is False
    assert docs["datasheet:BROKEN"]["ineligible_reason"] == "PDF_READ_ERROR"
    assert docs["datasheet:BROKEN"]["page_count"] is None
    assert docs["datasheet:LM2596"]["eligible"] is True  # other documents are unaffected
    assert "cannot read BROKEN.pdf" in capsys.readouterr().err


def test_pdf_encrypted_with_empty_password_is_readable(kb):
    write_pdf(kb["data"] / "datasheets" / "LOCKED.pdf", pages=2, password="")
    doc = by_id(run(kb))["datasheet:LOCKED"]
    assert doc["eligible"] is True
    assert doc["page_count"] == 2


def test_pdf_encrypted_with_real_password_is_a_read_error(kb):
    write_pdf(kb["data"] / "datasheets" / "SECRET.pdf", pages=2, password="hunter2")
    doc = by_id(run(kb))["datasheet:SECRET"]
    assert doc["eligible"] is False
    assert doc["ineligible_reason"] == "PDF_READ_ERROR"


# --- hashing, curation, orphans, determinism --------------------------------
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


def test_empty_curated_part_numbers_are_not_reset_to_stem(kb):
    run(kb)
    catalog = read_catalog(kb)
    for doc in catalog["documents"]:
        if doc["doc_id"] == "datasheet:LM2596":
            doc["part_numbers"] = []
    kb["catalog"].write_text(json.dumps(catalog), encoding="utf-8")

    assert by_id(run(kb))["datasheet:LM2596"]["part_numbers"] == []


def test_orphaned_entries_are_removed(kb, capsys):
    run(kb)
    (kb["data"] / "playbooks" / "rails.md").unlink()

    docs = by_id(run(kb))

    assert "playbook:rails" not in docs
    assert set(docs) == {"safety:smoke", "datasheet:LM2596"}
    assert "playbook:rails" in capsys.readouterr().out


def test_running_twice_is_byte_for_byte_identical(kb):
    run(kb)
    first = kb["catalog"].read_bytes()
    run(kb)
    assert kb["catalog"].read_bytes() == first


def test_catalog_never_contains_file_ids_or_timestamps(kb):
    catalog = run(kb)
    raw = kb["catalog"].read_text(encoding="utf-8").lower()

    assert "file_id" not in raw
    assert "generated_at" not in raw
    for doc in catalog["documents"]:
        assert not {"file_id", "generated_at", "timestamp"} & set(doc)


def test_invalid_existing_catalog_is_an_error_not_overwritten(kb):
    kb["catalog"].write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        run(kb)
    assert kb["catalog"].read_text(encoding="utf-8") == "{ not json"


# --- CLI --------------------------------------------------------------------
def test_cli_main_writes_catalog(kb, capsys):
    exit_code = main(["--data-dir", str(kb["data"]), "--catalog", str(kb["catalog"])])

    assert exit_code == 0
    assert set(by_id(read_catalog(kb))) == {"safety:smoke", "playbook:rails", "datasheet:LM2596"}
    assert "Indexed 3 documents" in capsys.readouterr().out


# --- the committed catalog --------------------------------------------------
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
        assert doc["triggers"], doc["doc_id"]
