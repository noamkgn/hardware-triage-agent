"""Offline tests for src/v4/ingestion.py.

Fast by design: unit tests use hand-written page Markdown or a 1-page synthetic PDF,
and the ground-truth tests only read the already-generated `data/ingested/*` files
(regenerate them with `.venv/Scripts/python.exe -m scripts.ingest_datasheets`).
"""

import json
import re
from pathlib import Path

import pymupdf
import pytest

from src.v4.ingestion import (
    CARD_MAX_CHARS,
    ChunkRecord,
    build_markdown,
    chunk_pages,
    decode_symbol_codes,
    find_sliced_words,
    has_clean_table,
    ingest_all,
    load_manifest,
    needs_pypdf_fallback,
)

INGESTED_DIR = Path(__file__).resolve().parent.parent / "data" / "ingested"

TABLE = "\n".join(
    ["|Pin|Name|Function|", "|---|---|---|"] + [f"|{i}|SIG{i}|{'x' * 60}|" for i in range(1, 40)]
)  # ~3 KB: far over the chunk target on purpose


# --------------------------------------------------------------------------- #
# Chunker
# --------------------------------------------------------------------------- #

def test_large_table_is_never_split():
    page = f"## Pins\n\nIntro text.\n\n{TABLE}\n\nTrailing text."
    chunks = chunk_pages("datasheet:x", [page])
    holders = [c for c in chunks if "|1|SIG1|" in c.text]
    assert len(holders) == 1
    for row_no in range(1, 40):
        assert f"|{row_no}|SIG{row_no}|" in holders[0].text
    assert holders[0].has_table
    assert sum(c.has_table for c in chunks) == 1


def test_page_and_section_tracking_with_unique_ids():
    pages = [
        "# Overview\n\n" + "Alpha sentence. " * 30,
        "More overview text on page two.\n\n## Electrical\n\n" + "Beta sentence. " * 30,
        "No heading on this page, so the last one carries over.",
    ]
    chunks = chunk_pages("datasheet:x", pages)
    ids = [c.chunk_id for c in chunks]
    assert len(ids) == len(set(ids))
    assert [c.chunk_id.rsplit("-c", 1)[1] for c in chunks] == [str(i) for i in range(1, len(chunks) + 1)]
    assert all(re.fullmatch(r"datasheet:x#p\d+-c\d+", i) for i in ids)

    electrical = [c for c in chunks if c.section_title == "Electrical"]
    assert electrical and electrical[0].page_start == 2
    last = chunks[-1]
    assert last.page_end == 3 and last.section_title == "Electrical"  # page 3 text joins the open chunk
    assert all(c.page_end >= c.page_start for c in chunks)


def test_section_title_falls_back_to_page_number():
    chunks = chunk_pages("datasheet:x", ["Plain text with no heading at all."])
    assert chunks[0].section_title == "Page 1"


def test_chunk_record_fields_are_consistent():
    chunk = chunk_pages("datasheet:x", ["# H\n\nSome body text here."])[0]
    assert isinstance(chunk, ChunkRecord)
    assert chunk.char_count == len(chunk.text)
    assert chunk.approx_tokens == max(1, len(chunk.text) // 4)


def test_heading_is_not_separated_from_its_table():
    chunks = chunk_pages("datasheet:x", [f"## Pin Description\n\n{TABLE}"])
    assert len(chunks) == 1
    assert chunks[0].section_title == "Pin Description" and chunks[0].has_table


# --------------------------------------------------------------------------- #
# Symbol decoding and the pypdf fallback detector
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("4.7 /C0109F", "4.7 µF"),
        ("100 k/C0087", "100 kΩ"),
        ("10 /C0109A", "10 µA"),
        ("TA = 25 C", "TA = 25 °C"),
        ("2 V", "±2 V"),
        ("Vripple /C0118 0.5 V", "Vripple ≤ 0.5 V"),
        ("R/C0113JA", "RθJA"),
        ("unknown /C0999 stays", "unknown /C0999 stays"),
    ],
)
def test_decode_symbol_codes(raw: str, expected: str):
    assert decode_symbol_codes(raw) == expected


SLICED_PAGE = "\n".join(
    ["|**Characteristic**|**Symbol**|", "|---|---|"]
    + [f"|Referenc<br>(Vin|e Voltage {n}|Vref|" for n in range(3)]
    + ["|Output C|urrent|Iout|"]
)
REFERENCE = "Reference Voltage Output Current Vin Vref Iout"
GLYPH = "�"  # what pymupdf4llm prints for an undecodable legacy-font glyph


def _never() -> str:
    raise AssertionError("reference text must not be extracted for this page")


def test_find_sliced_words_uses_reference_text():
    assert find_sliced_words("|Output C|urrent|Iout|", REFERENCE) == ["Current"]
    # "Half|duplex" is two real cells: the joined word is not in the reference text.
    assert find_sliced_words("|Half|duplex|", "Half duplex") == []


def test_garbled_table_page_triggers_fallback():
    assert needs_pypdf_fallback(SLICED_PAGE, lambda: REFERENCE)


def test_single_sliced_row_does_not_trigger_fallback():
    page = "\n".join(["|A|B|", "|---|---|", "|Output C|urrent|", "|1|2|", "|3|4|"])
    assert not needs_pypdf_fallback(page, lambda: REFERENCE)


def test_clean_table_page_does_not_trigger_fallback():
    page = "\n".join(["|Pin|Name|", "|---|---|", "|1|GND|", "|2|RESET|", "|3|VCC|", "|4|SDA|"])
    assert has_clean_table(page)
    assert not needs_pypdf_fallback(page, _never)


def test_picture_text_glyphs_do_not_trigger_fallback():
    page = f"# Title\n\n<!-- Start of picture text -->\n10 {GLYPH}F  4.7 {GLYPH}\n<!-- End of picture text -->\n\nClean prose."
    assert not needs_pypdf_fallback(page, _never)


def test_unit_glyph_in_prose_triggers_fallback_only_without_clean_table():
    prose = f"A minimum capacitance value of 4.7 {GLYPH}F with ESR of 33 m{GLYPH} is required."
    assert needs_pypdf_fallback(prose, lambda: "4.7 µF 33 mΩ")
    table = "\n".join(["|Sym|Val|", "|---|---|", f"|R{GLYPH}JA|160|", "|a|1|", "|b|2|"])
    assert not needs_pypdf_fallback(prose + "\n\n" + table, _never)


def test_build_markdown_marks_pypdf_pages():
    md = build_markdown(["one", "two"], [2])
    assert md.count("<!-- extractor: pypdf -->") == 1
    assert md.index("<!-- page: 2 -->") < md.index("<!-- extractor: pypdf -->")


# --------------------------------------------------------------------------- #
# ingest_all on a tiny synthetic PDF
# --------------------------------------------------------------------------- #

def _make_pdf(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "ZX100 Demo Regulator", fontsize=20)
    page.insert_text((72, 120), "A small synthetic part used only for offline ingestion tests.", fontsize=11)
    doc.save(str(path))
    doc.close()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "data" / "datasheets").mkdir(parents=True)
    _make_pdf(tmp_path / "data" / "datasheets" / "zx100.pdf")
    return tmp_path


def _run(project: Path) -> Path:
    out = project / "data" / "ingested"
    ingest_all(project / "data", out, project)
    return out


def test_new_pdf_without_catalog_is_ingested(project: Path):
    assert not (project / "data" / "catalog.json").exists()
    out = _run(project)
    entry = load_manifest(out / "manifest.json").get("datasheet:zx100")
    assert entry is not None and entry.eligible and entry.ineligible_reason is None
    assert entry.part_numbers == ("ZX100",)
    assert "ZX100" in entry.title
    assert entry.page_count == 1 and entry.chunk_count >= 1
    assert "<!-- page: 1 -->" in (out / "zx100.md").read_text(encoding="utf-8")


def test_catalog_metadata_is_reused_when_present(project: Path):
    catalog = {
        "documents": [
            {
                "doc_id": "datasheet:zx100",
                "title": "Curated Title",
                "manufacturer": "Acme",
                "part_numbers": ["ZX100", "ZX100-A"],
                "aliases": ["demo reg"],
                "variants": ["ZX100-B"],
                "summary": "Curated summary.",
            }
        ]
    }
    (project / "data" / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    out = _run(project)
    entry = load_manifest(out / "manifest.json").documents[0]
    assert (entry.title, entry.manufacturer) == ("Curated Title", "Acme")
    assert entry.part_numbers == ("ZX100", "ZX100-A") and entry.variants == ("ZX100-B",)
    card = (out / "zx100.card.md").read_text(encoding="utf-8")
    assert "Curated summary." in card and "Acme" in card


def test_output_is_deterministic_and_posix(project: Path):
    out = _run(project)
    names = ["manifest.json", "zx100.md", "zx100.chunks.json", "zx100.card.md"]
    first = {n: (out / n).read_bytes() for n in names}
    out = _run(project)
    assert {n: (out / n).read_bytes() for n in names} == first
    assert all(b"\r" not in data for data in first.values())

    entry = load_manifest(out / "manifest.json").documents[0]
    for rel in (entry.source_pdf, entry.markdown_path, entry.chunks_path, entry.card_path):
        assert rel is not None and "\\" not in rel
    assert entry.markdown_path == "data/ingested/zx100.md"


def test_unreadable_pdf_is_reported_not_raised(project: Path):
    (project / "data" / "datasheets" / "broken.pdf").write_bytes(b"not a pdf")
    out = _run(project)
    manifest = load_manifest(out / "manifest.json")
    broken = manifest.get("datasheet:broken")
    assert broken is not None and not broken.eligible
    assert broken.ineligible_reason == "PDF_READ_ERROR"
    assert manifest.get("datasheet:zx100").eligible


def test_stale_outputs_are_removed_when_pdf_is_deleted(project: Path):
    out = _run(project)
    (project / "data" / "datasheets" / "zx100.pdf").unlink()
    _run(project)
    assert not list(out.glob("zx100*"))
    assert load_manifest(out / "manifest.json").documents == ()


# --------------------------------------------------------------------------- #
# Ground truth on the generated data/ingested/* files
# --------------------------------------------------------------------------- #

def _manifest():
    return load_manifest(INGESTED_DIR / "manifest.json")


def _chunks(stem: str) -> list[dict]:
    return json.loads((INGESTED_DIR / f"{stem}.chunks.json").read_text(encoding="utf-8"))


def _all_text(stem: str) -> str:
    return "\n".join(c["text"] for c in _chunks(stem))


def _table_text(stem: str) -> str:
    return "\n".join(c["text"] for c in _chunks(stem) if c["has_table"])


def test_manifest_covers_all_five_datasheets():
    manifest = _manifest()
    assert [d.doc_id for d in manifest.documents] == sorted(
        f"datasheet:{s}" for s in ("lm75b", "max485", "max809", "ncp1117", "pca9548a")
    )
    for doc in manifest.documents:
        assert doc.eligible and doc.chunk_count > 0 and doc.table_chunk_count > 0
        assert doc.card_approx_tokens <= 550
        assert len(_chunks(doc.doc_id.split(":")[1])) == doc.chunk_count
        card = (INGESTED_DIR / f"{doc.doc_id.split(':')[1]}.card.md").read_text(encoding="utf-8")
        assert len(card) <= CARD_MAX_CHARS


def test_generated_chunk_ids_are_unique_and_well_formed():
    for doc in _manifest().documents:
        chunks = _chunks(doc.doc_id.split(":")[1])
        ids = [c["chunk_id"] for c in chunks]
        assert len(ids) == len(set(ids))
        assert all(re.fullmatch(re.escape(doc.doc_id) + r"#p\d+-c\d+", i) for i in ids)


def test_generated_manifest_paths_are_posix():
    for doc in _manifest().documents:
        assert not any("\\" in p for p in (doc.source_pdf, doc.markdown_path, doc.chunks_path, doc.card_path))


def test_pca9548a_ground_truth():
    text, tables = _all_text("pca9548a"), _table_text("pca9548a")
    # The PDF never prints 0x70/0x77; the address is drawn as a figure "1 1 1 0 A2 A1 A0 R/W".
    assert "1 1 1 0 A2 A1 A0" in text
    assert "SO24" in text and "HVQFN24" in text and "RESET" in text
    # Table 3 pinout survived as a real Markdown table with both package pin columns.
    assert "|RESET|3|24|active LOW reset input|" in tables
    assert "|VDD|24|21|supply voltage|" in tables


def test_ncp1117_ground_truth():
    text, tables = _all_text("ncp1117"), _table_text("ncp1117")
    assert "|Input Voltage (Note 1)|Vin|20|V|" in tables  # clean table kept (pymupdf4llm page)
    assert "20 V" in text
    # ESR requirement is prose; legacy Symbol-font units must be decoded, not "�".
    assert "4.7 µF" in text and "33 mΩ" in text and "2.2 Ω" in text and "ESR" in text
    # Electrical characteristics page 3 was re-extracted with pypdf.
    assert "5.0 V (Vin = 7.0 V" in text and "6.5 V" in text
    for corrupted in ("|50 V|", "Vi= 65 V", "C|urrent", "|Referenc<br>", "/C0109", "/C0087"):
        assert corrupted not in text


def test_pypdf_fallback_pages_are_recorded():
    manifest = _manifest()
    assert manifest.get("datasheet:ncp1117").fallback_pages == (3, 9, 10, 11)
    # Clean-table datasheets must not lose their pymupdf4llm tables.
    assert manifest.get("datasheet:pca9548a").fallback_pages == ()
    assert manifest.get("datasheet:max485").fallback_pages == ()
    md = (INGESTED_DIR / "ncp1117.md").read_text(encoding="utf-8")
    assert md.count("<!-- extractor: pypdf -->") == 4


def test_max809_ground_truth():
    text, tables = _all_text("max809"), _table_text("max809")
    assert "|1|GND|Ground|" in tables
    assert "|3|VCC|" in tables
    assert re.search(r"\|2\|RESET", tables)
    assert "GND" in text and "RESET" in text and "VCC" in text and "6.0" in tables


def test_max485_ground_truth():
    text, tables = _all_text("max485"), _table_text("max485")
    assert "Receiver Output Enable" in tables and "Driver Output Enable" in tables
    assert re.search(r"\|\*?\*?DE\b", tables) or "|DE|" in tables
    assert "4.75" in tables and "5.25" in tables
    assert "|2.5|" in tables  # data-rate column of the selection table (Mbps)
    assert "(Mbps)" in text


def test_lm75b_ground_truth():
    doc = _manifest().get("datasheet:lm75b")
    assert doc is not None and doc.eligible and doc.page_count == 37
    text = _all_text("lm75b")
    assert "1001" in text  # fixed MSBs of the 7-bit I2C address
    assert "Table 4. Address table" in _table_text("lm75b")
    for pin in ("A2", "A1", "A0"):
        assert re.search(rf"\b{pin}\b", text)
