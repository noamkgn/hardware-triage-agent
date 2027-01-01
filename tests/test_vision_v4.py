"""Offline tests for src/v4/vision.py: visual index, safe PDF path, figure fast-path, PNG rendering.

Real PDFs in data/datasheets are read with pymupdf (no network, no API key, nothing written to disk).
"""

import base64
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import src.v4.vision as vision
from src.v4.ingestion import load_manifest
from src.v4.vision import (
    DEFAULT_VISION_DETAIL,
    DEFAULT_VISION_DPI,
    DEFAULT_VISUAL_INDEX_MAX_CHARS,
    MAX_VISION_PAGES_PER_TURN,
    DocumentVisualIndex,
    RenderedPageImage,
    V4VisionMeta,
    VisualPageEntry,
    build_visual_index,
    clear_visual_index_cache,
    extract_explicit_figure_numbers,
    render_pdf_pages,
    resolve_pdf_path,
    select_fast_path_pages,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = load_manifest(PROJECT_ROOT / "data" / "ingested" / "manifest.json")
PCA = "datasheet:pca9548a"
PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def pdf(doc_id: str) -> Path:
    return resolve_pdf_path(doc_id, MANIFEST, PROJECT_ROOT)


@pytest.fixture(scope="module")
def indexes() -> dict[str, DocumentVisualIndex]:
    return {d.doc_id: build_visual_index(d.doc_id, pdf(d.doc_id)) for d in MANIFEST.documents}


def pages_of(index: DocumentVisualIndex) -> dict[int, VisualPageEntry]:
    return {e.page: e for e in index.entries}


# --------------------------------------------------------------------------- #
# resolve_pdf_path
# --------------------------------------------------------------------------- #

def with_source(source_pdf: str, **extra):
    entry = MANIFEST.get(PCA).model_copy(update={"source_pdf": source_pdf, **extra})
    return MANIFEST.model_copy(update={"documents": (entry,)})


def test_resolve_real_pdfs_for_all_five_datasheets():
    for doc in MANIFEST.documents:
        path = resolve_pdf_path(doc.doc_id, MANIFEST, PROJECT_ROOT)
        assert path.is_file() and path.suffix == ".pdf" and path.is_relative_to(PROJECT_ROOT.resolve())


def test_resolve_sha256_verification():
    assert resolve_pdf_path(PCA, MANIFEST, PROJECT_ROOT, verify_sha256=True).name == "pca9548a.pdf"
    bad = with_source("data/datasheets/pca9548a.pdf", source_sha256="0" * 64)
    with pytest.raises(ValueError, match="sha256"):
        resolve_pdf_path(PCA, bad, PROJECT_ROOT, verify_sha256=True)
    # Without verification a wrong hash is not looked at.
    assert resolve_pdf_path(PCA, bad, PROJECT_ROOT).is_file()


def test_resolve_unknown_and_ineligible_documents():
    with pytest.raises(ValueError, match="not in the ingestion manifest"):
        resolve_pdf_path("datasheet:nope", MANIFEST, PROJECT_ROOT)
    ineligible = with_source("data/datasheets/pca9548a.pdf", eligible=False, ineligible_reason="PDF_READ_ERROR")
    with pytest.raises(ValueError, match="not eligible"):
        resolve_pdf_path(PCA, ineligible, PROJECT_ROOT)


@pytest.mark.parametrize(
    "source",
    [
        "../secret.pdf",
        "data/../../secret.pdf",
        "data\\..\\..\\secret.pdf",
        "/etc/passwd.pdf",
        "C:/Windows/x.pdf",
        "C:\\Windows\\x.pdf",
        "\\\\server\\share\\x.pdf",
    ],
)
def test_resolve_rejects_traversal_and_absolute_paths(source):
    with pytest.raises(ValueError):
        resolve_pdf_path(PCA, with_source(source), PROJECT_ROOT)


def test_resolve_rejects_absolute_path_inside_the_project():
    absolute = str(pdf(PCA))
    with pytest.raises(ValueError, match="relative"):
        resolve_pdf_path(PCA, with_source(absolute), PROJECT_ROOT)


def test_resolve_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        resolve_pdf_path(PCA, with_source("data/datasheets/pca9548a.pdf"), tmp_path)


def test_resolve_rejects_symlink_escape(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.pdf").write_bytes(b"%PDF-1.4")
    root = tmp_path / "root"
    root.mkdir()
    try:
        (root / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this machine")
    with pytest.raises(ValueError, match="escapes"):
        resolve_pdf_path(PCA, with_source("link/x.pdf"), root)


# --------------------------------------------------------------------------- #
# build_visual_index on the five real PDFs
# --------------------------------------------------------------------------- #

def test_pca9548a_index_pages_and_figures(indexes):
    index = indexes[PCA]
    by_page = pages_of(index)
    assert index.page_count == 30
    assert 1 in by_page[3].figure_numbers and "Block diagram" in by_page[3].labels[0]
    assert by_page[4].figure_numbers == (2, 3, 4) and "Pin configuration" in by_page[4].labels[0]
    assert by_page[8].figure_numbers == (7,) and by_page[8].labels == ("Pass gate voltage versus supply voltage",)
    assert by_page[11].figure_numbers == (12, 13)  # prose "Figure 12." lines are not captions
    assert by_page[11].labels[0] == "Write control register"
    assert by_page[12].figure_numbers == (14,)
    assert by_page[17].figure_numbers == (15, 16, 17)
    assert index.resolve_figure_pages([7, 14, 15, 16, 7]) == (8, 12, 17)
    assert index.resolve_figure_pages([999]) == ()
    # Text-only pages (table of contents, legal text, tables) are not listed.
    assert not {1, 2, 5, 7, 27, 28, 29, 30} & set(by_page)
    assert all(e.image_count == 0 for e in index.entries)  # NXP PDFs are vector-only


def test_lm75b_index(indexes):
    by_page = pages_of(indexes["datasheet:lm75b"])
    assert by_page[4].figure_numbers == (1, 2, 3, 4, 5)
    assert by_page[6].figure_numbers == (6,)
    assert by_page[16].figure_numbers == (13,) and by_page[16].labels == ("Typical application",)
    assert by_page[21].figure_numbers == (14, 15, 16, 17, 18, 19)
    assert by_page[22].figure_numbers == (20,) and by_page[22].labels == ("Timing diagram",)
    assert 37 not in by_page and 1 not in by_page  # TOC lines with dotted leaders are not headings
    assert all(";" not in label[-1:] for e in by_page.values() for label in e.labels)


def test_max485_index_uses_the_one_line_caption_layout(indexes):
    by_page = pages_of(indexes["datasheet:max485"])
    assert by_page[7].figure_numbers == (1,) and by_page[7].labels[0].startswith("MAX481/MAX483/MAX485")
    assert by_page[9].figure_numbers == (4, 5, 6, 7)
    assert by_page[12].figure_numbers == (14, 15, 16, 17, 18)
    # Page 13 mentions "Figure 23." in prose and "Figures 19 and 20 show": only real captions count.
    assert by_page[13].figure_numbers == (19, 20, 21)
    assert by_page[14].figure_numbers == (22, 23)
    assert 2 not in by_page  # "Figure 4" appears there only inside sentences


def test_max809_index_ignores_the_logo_image(indexes):
    index = indexes["datasheet:max809"]
    by_page = pages_of(index)
    assert by_page[1].figure_numbers == (1,) and "Pin configuration" in by_page[1].labels
    assert by_page[6].figure_numbers == (4, 5, 6, 7, 8, 9)
    assert by_page[7].figure_numbers == (10, 11, 12, 13, 14)
    assert by_page[8].figure_numbers == (15,)
    assert by_page[9].figure_numbers == (16, 17, 18)
    for page in (3, 4, 5, 10, 11, 12, 13):  # image_count is 1 there (logo), but nothing is a figure
        assert page not in by_page


def test_ncp1117_index_includes_heading_only_page(indexes):
    by_page = pages_of(indexes["datasheet:ncp1117"])
    assert by_page[1].figure_numbers == () and by_page[1].labels == ("Pin configuration",)
    assert by_page[2].figure_numbers == (1, 2, 3)
    assert by_page[5].figure_numbers == (4, 5, 6, 7, 8, 9)
    assert by_page[6].figure_numbers == (10, 11, 12, 13, 14)
    assert by_page[11].figure_numbers == (27, 28, 29, 30, 31, 32)
    assert indexes["datasheet:ncp1117"].resolve_figure_pages([12]) == (6,)


def test_entries_are_sorted_unique_and_in_range(indexes):
    for index in indexes.values():
        pages = [e.page for e in index.entries]
        assert pages == sorted(set(pages)) and all(1 <= p <= index.page_count for p in pages)
        seen: list[int] = []
        for e in index.entries:
            assert len(e.labels) >= len(e.figure_numbers)
            seen += e.figure_numbers
        assert len(seen) == len(set(seen))  # every figure number is indexed once per document


def test_format_for_prompt_is_compact_and_deterministic(indexes):
    for index in indexes.values():
        text = index.format_for_prompt()
        assert 0 < len(text) <= DEFAULT_VISUAL_INDEX_MAX_CHARS
        assert text == index.format_for_prompt()
        assert all(line.startswith("p.") for line in text.splitlines() if not line.startswith("(+"))
    assert "p.8: Fig 7 - Pass gate voltage versus supply voltage" in indexes[PCA].format_for_prompt()
    assert "p.12: Fig 14 - Typical application" in indexes[PCA].format_for_prompt()


def test_format_for_prompt_drops_boilerplate_first(indexes):
    index = indexes["datasheet:lm75b"]
    text = index.format_for_prompt(max_chars=600)
    assert len(text) <= 600 and text.splitlines()[-1].startswith("(+") and "more visual pages not listed" in text
    assert "p.4:" in text and "p.22:" in text  # block diagram / pinout / timing survive
    assert "p.30:" not in text and "p.26:" not in text  # footprints and package outlines go first
    assert len(index.format_for_prompt(max_chars=40)) <= 40
    with pytest.raises(ValueError):
        index.format_for_prompt(max_chars=0)


def test_index_cache_hit_does_not_parse_again(monkeypatch):
    clear_visual_index_cache()
    first = build_visual_index(PCA, pdf(PCA))

    def boom(*args, **kwargs):
        raise AssertionError("the PDF must not be opened again on a cache hit")

    monkeypatch.setattr(vision.pymupdf, "open", boom)
    assert build_visual_index(PCA, pdf(PCA)) is first
    monkeypatch.undo()
    clear_visual_index_cache()
    rebuilt = build_visual_index(PCA, pdf(PCA))
    assert rebuilt is not first and rebuilt == first


# --------------------------------------------------------------------------- #
# Fast-Path
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Check Fig 7", (7,)),
        ("See Figure 14 please", (14,)),
        ("what does fig. 7 show?", (7,)),
        ("FIGURE 3 and figure 3 again", (3,)),
        ("Compare Figs. 15-16", (15, 16)),
        ("Compare Figs 15\u201316", (15, 16)),
        ("Figs. 15 and 16", (15, 16)),
        ("Figures 15, 16", (15, 16)),
        ("Figures 15, 16 and 17", (15, 16, 17)),
        ("Fig. 7 and Fig. 14", (7, 14)),
        ("Fig 14, then Fig 7, then Fig 14", (14, 7)),
        ("Figs 1-999", (1, 999)),  # a huge range is not expanded
        ("Figs 9-3", (9, 3)),  # a reversed range is not expanded
        ("Fig 999", (999,)),
    ],
)
def test_extract_explicit_figure_numbers(message, expected):
    assert extract_explicit_figure_numbers(message) == expected


@pytest.mark.parametrize(
    "message",
    [
        "",
        "Which pin is RESET? Is there a schematic, graph or curve for the timing?",
        "How do I wire it, and what does the datasheet say about the PCA9548A or MAX809STRG?",
        "I want to configure the figure of merit",  # "configure" / "figure" are not references
        "Figure out why it fails",
        "Fig",
        "Fig x",
        "Fig 3V3 rail",
        "Fig 12345",
        "reconfig 7 times",
        "pin 7, page 12, 3.3 V",
    ],
)
def test_no_false_positive_figure_references(message):
    assert extract_explicit_figure_numbers(message) == ()


def test_benchmark_user_turns_never_trigger_the_fast_path(indexes):
    cases = json.loads((PROJECT_ROOT / "data" / "eval_cases_benchmark.json").read_text(encoding="utf-8"))
    messages = [turn["message"] for case in cases for turn in case["turns"]]
    assert len(messages) == 12
    for message in messages:
        assert extract_explicit_figure_numbers(message) == (), message
        for index in indexes.values():
            assert select_fast_path_pages(message, index) == ()


def test_select_fast_path_pages(indexes):
    index = indexes[PCA]
    assert select_fast_path_pages("Check Fig 7", index) == (8,)
    assert select_fast_path_pages("Fig. 7 and Fig. 14", index) == (8, 12)
    assert select_fast_path_pages("Compare Figs. 15-16", index) == (17,)  # same page, deduplicated
    assert select_fast_path_pages("Fig 999", index) == ()
    assert select_fast_path_pages("no figure named", index) == ()
    assert select_fast_path_pages("Fig 14 then Fig 7", index) == (12, 8)  # order as asked


def test_fast_path_is_capped(indexes):
    index = indexes[PCA]
    message = "Look at Fig 7, Fig 14 and Fig 15 together"
    assert index.resolve_figure_pages([7, 14, 15]) == (8, 12, 17)
    assert select_fast_path_pages(message, index) == (8, 12)
    assert len(select_fast_path_pages(message, index)) == MAX_VISION_PAGES_PER_TURN
    assert select_fast_path_pages(message, index, max_pages=3) == (8, 12, 17)
    with pytest.raises(ValueError):
        select_fast_path_pages(message, index, max_pages=0)


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def test_render_pca9548a_pages_8_and_12():
    images = render_pdf_pages(PCA, pdf(PCA), [8, 12])
    assert [i.page for i in images] == [8, 12]
    for image in images:
        assert isinstance(image, RenderedPageImage) and image.doc_id == PCA and image.dpi == DEFAULT_VISION_DPI == 150
        prefix = "data:image/png;base64,"
        assert image.data_url.startswith(prefix)
        png = base64.b64decode(image.data_url[len(prefix):], validate=True)
        assert png.startswith(PNG_HEADER)
        assert len(png) == image.png_bytes_len
        assert 20_000 < image.png_bytes_len < 1_000_000
        assert (image.width, image.height) == (1241, 1755)  # A4 at 150 DPI


def test_render_dpi_changes_the_size():
    (low,) = render_pdf_pages(PCA, pdf(PCA), [8], dpi=72)
    (high,) = render_pdf_pages(PCA, pdf(PCA), [8], dpi=200)
    assert low.width < high.width == 1654 and high.height == 2339


@pytest.mark.parametrize(
    "pages",
    [[0], [-1], [31], [True], [8, True], [8.0], ["8"], [None], [8, 12, 999], [8, 12, 0]],
)
def test_render_rejects_invalid_pages(pages):
    with pytest.raises(ValueError):
        render_pdf_pages(PCA, pdf(PCA), pages)


def test_render_rejects_empty_pages_and_bad_limits():
    with pytest.raises(ValueError):
        render_pdf_pages(PCA, pdf(PCA), [])
    for dpi in (0, -150):
        with pytest.raises(ValueError):
            render_pdf_pages(PCA, pdf(PCA), [8], dpi=dpi)
    for max_pages in (0, -1):
        with pytest.raises(ValueError):
            render_pdf_pages(PCA, pdf(PCA), [8], max_pages=max_pages)


def test_render_deduplicates_then_caps():
    assert [i.page for i in render_pdf_pages(PCA, pdf(PCA), [8, 8])] == [8]
    assert [i.page for i in render_pdf_pages(PCA, pdf(PCA), [8, 12, 17])] == [8, 12]
    assert [i.page for i in render_pdf_pages(PCA, pdf(PCA), [8, 8, 12, 12, 17])] == [8, 12]
    assert [i.page for i in render_pdf_pages(PCA, pdf(PCA), [8, 12, 17], max_pages=3)] == [8, 12, 17]


def test_render_writes_nothing_to_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    render_pdf_pages(PCA, pdf(PCA), [8])
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #

def test_vision_meta_defaults():
    meta = V4VisionMeta()
    assert meta.triggered is False and meta.trigger_mode == "none" and meta.doc_id is None
    assert meta.requested_pages == () and meta.rendered_pages == ()
    assert meta.dpi == DEFAULT_VISION_DPI and meta.detail == DEFAULT_VISION_DETAIL == "high"
    assert meta.total_png_bytes == 0 and meta.render_latency_ms == 0.0 and meta.reason is None


def test_models_are_frozen_and_forbid_extra_fields():
    entry = VisualPageEntry(page=3)
    index = DocumentVisualIndex(doc_id=PCA, page_count=30, entries=(entry,))
    image = RenderedPageImage(doc_id=PCA, page=8, dpi=150, width=1, height=1, png_bytes_len=1, data_url="data:image/png;base64,AA==")
    meta = V4VisionMeta()
    for instance, field, value in (
        (entry, "page", 4),
        (index, "doc_id", "x"),
        (image, "dpi", 72),
        (meta, "triggered", True),
    ):
        with pytest.raises(ValidationError):
            setattr(instance, field, value)
    for model, kwargs in (
        (VisualPageEntry, {"page": 1, "extra": 1}),
        (DocumentVisualIndex, {"doc_id": "d", "page_count": 1, "entries": (), "extra": 1}),
        (RenderedPageImage, {**image.model_dump(), "extra": 1}),
        (V4VisionMeta, {"extra": 1}),
    ):
        with pytest.raises(ValidationError):
            model(**kwargs)


def test_model_validation():
    with pytest.raises(ValidationError):
        VisualPageEntry(page=0)
    with pytest.raises(ValidationError):
        V4VisionMeta(trigger_mode="magic")
    with pytest.raises(ValidationError):
        V4VisionMeta(detail="ultra")
    assert V4VisionMeta(trigger_mode="tool_pull", detail="original").detail == "original"
