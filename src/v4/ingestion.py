"""Offline PDF -> Markdown datasheet ingestion for v4.

Pipeline per PDF in ``<data_dir>/datasheets``:

    PDF --pymupdf4llm--> per-page Markdown --> ``<stem>.md``        (with page markers)
                                           --> ``<stem>.chunks.json`` (table-preserving chunks)
                                           --> ``<stem>.card.md``     (compact Component Card)

plus one ``manifest.json`` listing every document. Everything is deterministic:
no LLM calls, no timestamps, UTF-8 with LF line endings, entries sorted by doc_id.
"""

import hashlib
import json
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

SCHEMA_VERSION = 1

# Chunking targets (characters). Tables are exempt: they are never split.
CHUNK_TARGET_CHARS = 1100
CHUNK_MAX_CHARS = 1400

# Component Card limits.
CARD_MAX_CHARS = 2000
CARD_SUMMARY_MAX_CHARS = 400

PDF_READ_ERROR = "PDF_READ_ERROR"

_HEADING_RE = re.compile(r"^#{1,6}\s+(.*\S)\s*$")
_PAGE_MARKER = "<!-- page: {n} -->"
_TAG_RE = re.compile(r"<[^>]+>")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ChunkRecord(_Strict):
    chunk_id: str  # "<doc_id>#p<page_start>-c<seq>", seq is 1-based per document
    doc_id: str
    section_title: str
    page_start: int
    page_end: int
    has_table: bool
    char_count: int
    approx_tokens: int
    text: str


class IngestedDocEntry(_Strict):
    doc_id: str
    title: str
    manufacturer: str | None
    source_pdf: str  # POSIX relative path
    source_sha256: str
    page_count: int
    eligible: bool
    ineligible_reason: str | None
    markdown_path: str | None  # POSIX relative paths; None when the PDF was unreadable
    chunks_path: str | None
    card_path: str | None
    chunk_count: int
    table_chunk_count: int
    card_approx_tokens: int
    part_numbers: tuple[str, ...]
    aliases: tuple[str, ...]
    variants: tuple[str, ...]
    fallback_pages: tuple[int, ...] = ()  # 1-based pages re-extracted with pypdf


class IngestionManifest(_Strict):
    schema_version: int = SCHEMA_VERSION
    documents: tuple[IngestedDocEntry, ...]

    def get(self, doc_id: str) -> IngestedDocEntry | None:
        for doc in self.documents:
            if doc.doc_id == doc_id:
                return doc
        return None


def load_manifest(path: Path) -> IngestionManifest:
    return IngestionManifest.model_validate_json(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# PDF -> Markdown
# --------------------------------------------------------------------------- #

def convert_pdf(pdf_path: Path) -> tuple[list[str], list[int]]:
    """Return (one Markdown string per page, 1-based pages that used the pypdf fallback).

    pymupdf4llm is the primary converter. A page whose Markdown shows structural
    corruption (see `needs_pypdf_fallback`) is replaced by decoded pypdf text.
    Raises on unreadable/encrypted PDFs.
    """
    import pymupdf
    import pymupdf4llm

    with pymupdf.open(str(pdf_path)) as doc:
        if doc.needs_pass:
            raise ValueError("PDF is encrypted")
    page_chunks = pymupdf4llm.to_markdown(str(pdf_path), page_chunks=True, write_images=False)
    pages = [normalize_newlines(chunk["text"]) for chunk in page_chunks]

    fallback_pages: list[int] = []
    reader = _open_pypdf(pdf_path, expected_pages=len(pages))
    if reader is not None:
        for index, markdown in enumerate(pages):
            cache: list[str] = []

            def reference(i: int = index, c: list[str] = cache) -> str:
                if not c:
                    c.append(_pypdf_page_text(reader, i))
                return c[0]

            if needs_pypdf_fallback(markdown, reference):
                pages[index] = reference().strip()
                fallback_pages.append(index + 1)
    return pages, fallback_pages


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


# --------------------------------------------------------------------------- #
# pypdf fallback for pages pymupdf4llm extracts badly
# --------------------------------------------------------------------------- #

# Legacy datasheet fonts encode Greek letters/math as Adobe-Symbol style glyphs, which
# pypdf prints as "/C0<code>" (for example "4.7 /C0109F"). Codes marked "observed" were
# found in the ncp1117 / max809 PDFs and checked against the surrounding text; the rest are
# the standard Adobe Symbol codes (also reachable as U+F0xx private-use characters).
SYMBOL_CODES: dict[int, str] = {
    41: "+", 42: "−", 43: "=", 68: "Δ", 71: "G", 87: "Ω", 109: "µ", 112: "π",  # observed
    113: "θ", 117: "≥", 118: "≤", 119: "≥", 466: "(", 467: ")",  # observed
    163: "≤", 176: "°", 177: "±", 179: "≥", 180: "×",  # standard Symbol
}
_SYMBOL_RE = re.compile(r"/C0(\d{3})")
_PICTURE_RE = re.compile(r"<!-- Start of picture text -->.*?<!-- End of picture text -->", re.DOTALL)
_TABLE_SEPARATOR_RE = re.compile(r"^\|\s*:?-{3,}")
_UNIT_GLYPH_RE = re.compile(r"\d\s*[A-Za-z]{0,2}\s?\ufffd")
_MIN_CLEAN_TABLE_ROWS = 3
# One sliced label cell leaves the rest of a table aligned and usable (pca9548a/lm75b have
# such pages); several sliced rows mean the table extraction itself is failing (ncp1117).
_MIN_SLICED_ROWS = 3


def decode_symbol_codes(text: str) -> str:
    """Replace "/C0109"-style Symbol codes (and U+F0xx glyphs) with real characters.

    Unknown codes are left untouched so they stay visible instead of being dropped.
    """

    def replace(match: re.Match[str]) -> str:
        return SYMBOL_CODES.get(int(match.group(1)), match.group(0))

    text = _SYMBOL_RE.sub(replace, text)
    return "".join(SYMBOL_CODES.get(ord(ch) - 0xF000, ch) if "\uf000" <= ch <= "\uf0ff" else ch for ch in text)


@contextmanager
def _quiet_pdf_loggers() -> Iterator[None]:
    """Silence pypdf/fontTools font warnings only; real read errors are exceptions."""
    loggers = [logging.getLogger(name) for name in ("pypdf", "fontTools")]
    previous = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        for logger, level in zip(loggers, previous):
            logger.setLevel(level)


def _open_pypdf(pdf_path: Path, expected_pages: int) -> Any | None:
    """A pypdf reader whose page count matches pymupdf, else None (no fallback possible)."""
    from pypdf import PdfReader

    with _quiet_pdf_loggers():
        reader = PdfReader(str(pdf_path))
        return reader if len(reader.pages) == expected_pages else None


def _pypdf_page_text(reader: Any, index: int) -> str:
    with _quiet_pdf_loggers():
        return normalize_newlines(decode_symbol_codes(reader.pages[index].extract_text() or ""))


def strip_picture_text(markdown: str) -> str:
    """Remove diagram blocks: their garbage must not trigger the fallback."""
    return _PICTURE_RE.sub("", markdown)


def _table_rows(markdown: str) -> list[str]:
    return [line.strip() for line in markdown.split("\n") if line.strip().startswith("|")]


def has_clean_table(markdown: str) -> bool:
    """True if the page has a real Markdown table (separator row plus >= 3 rows)."""
    rows = _table_rows(strip_picture_text(markdown))
    return any(_TABLE_SEPARATOR_RE.match(r) for r in rows) and len(rows) >= _MIN_CLEAN_TABLE_ROWS


def find_sliced_words(markdown: str, reference_text: str) -> list[str]:
    """Words that a table has cut in two across neighbouring cells ("Output C|urrent").

    Two adjacent cells (compared line by line across `<br>`) are a slice when the last word
    of the left one plus the first word of the right one forms a word that really occurs in
    `reference_text`, while at least one of the two halves does not occur as a word there.
    """
    words = set(re.findall(r"\w+", reference_text))
    found: list[str] = []
    for row in _table_rows(strip_picture_text(markdown)):
        if _TABLE_SEPARATOR_RE.match(row):
            continue
        cells = [c.replace("**", "").strip() for c in row.strip("|").split("|")]
        for left, right in zip(cells, cells[1:]):
            for left_line, right_line in zip(left.split("<br>"), right.split("<br>")):
                tail = re.search(r"(\w+)$", left_line.strip())
                head = re.match(r"([a-z]\w*)", right_line.strip())
                if not tail or not head:
                    continue
                joined = tail.group(1) + head.group(1)
                if joined in words and (tail.group(1) not in words or head.group(1) not in words):
                    found.append(joined)
    return found


def has_unit_glyph_in_prose(markdown: str) -> bool:
    """A replacement glyph right after a number/unit ("4.7 \ufffdF") outside tables and diagrams."""
    prose = [line for line in strip_picture_text(markdown).split("\n") if not line.strip().startswith("|")]
    return any(_UNIT_GLYPH_RE.search(line) for line in prose)


def needs_pypdf_fallback(markdown: str, reference: Callable[[], str]) -> bool:
    """Decide whether a page's pymupdf4llm Markdown is structurally corrupt.

    1. Several table rows sliced mid-word (checked against the decoded pypdf text from
       `reference`), or
    2. Replacement glyphs inside numeric/unit prose on a page with no clean table.
    Picture-text blocks are ignored. `reference` is only called when a cheap check suspects
    a problem, so clean pages never pay for a pypdf extraction.
    """
    body = strip_picture_text(markdown)
    if not body.strip():
        return False
    rows = [r for r in _table_rows(body) if not _TABLE_SEPARATOR_RE.match(r)]
    if re.search(r"[A-Za-z]\|[a-z]|[A-Za-z]<br>", "\n".join(rows).replace("**", "")):
        text = reference()
        if text.strip() and sum(bool(find_sliced_words(row, text)) for row in rows) >= _MIN_SLICED_ROWS:
            return True
    if has_unit_glyph_in_prose(markdown) and not has_clean_table(markdown):
        return bool(reference().strip())
    return False


def build_markdown(pages: list[str], fallback_pages: list[int] | None = None) -> str:
    """Join pages with explicit ``<!-- page: N -->`` markers (1-based).

    Pages that came from the pypdf fallback also carry ``<!-- extractor: pypdf -->``.
    """
    fallback = set(fallback_pages or [])
    parts = [
        f"{_PAGE_MARKER.format(n=n)}\n"
        + ("<!-- extractor: pypdf -->\n" if n in fallback else "")
        + f"\n{text.strip()}\n"
        for n, text in enumerate(pages, start=1)
    ]
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Chunker
# --------------------------------------------------------------------------- #

class _Block(BaseModel):
    kind: str  # "heading" | "table" | "text"
    text: str
    page: int


def _split_long_text(text: str) -> list[str]:
    """Split an over-long non-table paragraph on line, then hard character, boundaries."""
    if len(text) <= CHUNK_MAX_CHARS:
        return [text]
    pieces: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > CHUNK_MAX_CHARS:  # a single huge line: hard split
            if current:
                pieces.append(current)
                current = ""
            pieces.append(line[:CHUNK_MAX_CHARS])
            line = line[CHUNK_MAX_CHARS:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > CHUNK_MAX_CHARS and current:
            pieces.append(current)
            current = line
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def _page_blocks(text: str, page: int) -> list[_Block]:
    """Split one page into heading / table / text blocks. Table lines stay contiguous."""
    blocks: list[_Block] = []
    buffer: list[str] = []
    buffer_is_table = False

    def flush() -> None:
        nonlocal buffer, buffer_is_table
        body = "\n".join(buffer).strip()
        if body:
            if buffer_is_table:
                blocks.append(_Block(kind="table", text=body, page=page))
            else:
                for piece in _split_long_text(body):
                    blocks.append(_Block(kind="text", text=piece, page=page))
        buffer = []
        buffer_is_table = False

    for line in text.split("\n"):
        stripped = line.strip()
        is_table_line = stripped.startswith("|")
        if _HEADING_RE.match(stripped):
            flush()
            blocks.append(_Block(kind="heading", text=stripped, page=page))
        elif is_table_line != buffer_is_table and buffer:
            flush()
            buffer_is_table = is_table_line
            buffer.append(line)
        elif not stripped and not buffer_is_table:
            flush()  # blank line ends a paragraph
        elif not stripped and buffer_is_table:
            flush()  # blank line ends a table
        else:
            buffer_is_table = is_table_line
            buffer.append(line)
    flush()
    return blocks


def _clean_heading(raw: str) -> str:
    """Heading text without Markdown emphasis, HTML tags, or undecodable glyphs.

    Returns "" when nothing readable is left (some PDF headings are pure glyph noise).
    """
    text = _TAG_RE.sub("", raw).replace("*", "")
    text = "".join(ch for ch in text if ch.isprintable() and not ("" <= ch <= "") and ch != "�")
    text = re.sub(r"\s+", " ", text).strip()
    return text if sum(ch.isalnum() for ch in text) >= 2 else ""


def chunk_pages(doc_id: str, pages: list[str]) -> list[ChunkRecord]:
    """Deterministic, section-aware chunking that never splits a Markdown table."""
    blocks: list[_Block] = []
    for page_no, text in enumerate(pages, start=1):
        blocks.extend(_page_blocks(text, page_no))

    chunks: list[ChunkRecord] = []
    current: list[_Block] = []
    current_title = ""
    section = ""  # nearest heading seen so far

    def current_len() -> int:
        return len("\n\n".join(b.text for b in current))

    def flush() -> None:
        nonlocal current
        if not current:
            return
        text = "\n\n".join(b.text for b in current)
        page_start = current[0].page
        title = current_title or f"Page {page_start}"
        chunks.append(
            ChunkRecord(
                chunk_id=f"{doc_id}#p{page_start}-c{len(chunks) + 1}",
                doc_id=doc_id,
                section_title=title,
                page_start=page_start,
                page_end=current[-1].page,
                has_table=any(b.kind == "table" for b in current),
                char_count=len(text),
                approx_tokens=max(1, len(text) // 4),
                text=text,
            )
        )
        current = []

    for block in blocks:
        if block.kind == "heading":
            heading = _HEADING_RE.match(block.text)
            section = (heading and _clean_heading(heading.group(1))) or section
            if any(b.kind != "heading" for b in current):
                flush()  # a new section starts a new chunk (consecutive headings stay together)
            if not current:
                current_title = section
            current.append(block)
            continue

        has_body = any(b.kind != "heading" for b in current)  # headings never stand alone
        if has_body and current_len() + len(block.text) > (
            CHUNK_MAX_CHARS if block.kind == "text" else CHUNK_TARGET_CHARS
        ):
            flush()
        if not current:
            current_title = section
        current.append(block)
        # An oversized table stands alone: close it so text never gets glued on after it.
        if block.kind == "table" and current_len() > CHUNK_MAX_CHARS:
            flush()
        elif current_len() >= CHUNK_TARGET_CHARS:
            flush()
    flush()
    return chunks


# --------------------------------------------------------------------------- #
# Component Card
# --------------------------------------------------------------------------- #

def _clean_inline(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("**", "").replace("_", " ").replace("#", "")).strip()


def _first_page_hints(pages: list[str], fallback_title: str) -> tuple[str, str]:
    """Title and summary guessed from page 1 when the catalog has no entry."""
    first = pages[0] if pages else ""
    title = ""
    summary = ""
    for raw in first.split("\n"):
        line = _clean_inline(raw)
        if not line or line.startswith("|") or line.startswith("<!--"):
            continue
        if not title:
            title = line[:120]
            continue
        if len(line) >= 40:
            summary = line
            break
    return title or fallback_title, summary[:CARD_SUMMARY_MAX_CHARS]


def _drop_stale_sentences(summary: str) -> str:
    """Catalog summaries may mention the old 35-page attachment limit; v4 has no such limit."""
    sentences = re.split(r"(?<=\.)\s+", summary.strip())
    kept = [s for s in sentences if "ineligible" not in s.lower()]
    return " ".join(kept)


def _section_index(chunks: list[ChunkRecord]) -> list[str]:
    seen: set[tuple[int, str]] = set()
    lines: list[str] = []
    for chunk in chunks:
        key = (chunk.page_start, chunk.section_title)
        if key in seen or chunk.section_title.startswith("Page "):
            continue
        seen.add(key)
        lines.append(f"- p.{chunk.page_start}: {chunk.section_title[:80]}")
    return lines


def build_card(
    *,
    doc_id: str,
    title: str,
    manufacturer: str | None,
    part_numbers: tuple[str, ...],
    aliases: tuple[str, ...],
    variants: tuple[str, ...],
    summary: str,
    page_count: int,
    chunks: list[ChunkRecord],
) -> str:
    """Compact, deterministic card (hard cap CARD_MAX_CHARS). No LLM, no timestamps."""
    header = [f"# {title}", f"- doc_id: {doc_id}"]
    if manufacturer:
        header.append(f"- manufacturer: {manufacturer}")
    header.append(f"- part numbers: {', '.join(part_numbers)}")
    if aliases:
        header.append(f"- aliases: {', '.join(aliases)}")
    if variants:
        header.append(f"- variants: {', '.join(variants)}")
    header.append(f"- pages: {page_count}")
    if summary:
        header += ["", summary[:CARD_SUMMARY_MAX_CHARS]]
    header += ["", "## Section Index"]

    text = "\n".join(header)
    for line in _section_index(chunks):
        if len(text) + 1 + len(line) > CARD_MAX_CHARS - 4:
            text += "\n- ..."
            break
        text += "\n" + line
    return text[:CARD_MAX_CHARS] + "\n"


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #

def _load_catalog(data_dir: Path) -> dict[str, dict[str, Any]]:
    path = data_dir / "catalog.json"
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {doc["doc_id"]: doc for doc in raw.get("documents", [])}


def _rel(path: Path, project_root: Path) -> str:
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _write_text(path: Path, text: str) -> None:
    """UTF-8 with LF endings on every platform."""
    path.write_bytes(text.encode("utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    _write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ingest_one(
    pdf_path: Path, output_dir: Path, project_root: Path, catalog: dict[str, dict[str, Any]]
) -> IngestedDocEntry:
    stem = pdf_path.stem
    doc_id = f"datasheet:{stem}"
    meta = catalog.get(doc_id, {})
    source_pdf = _rel(pdf_path, project_root)
    sha = _sha256(pdf_path)

    try:
        pages, fallback_pages = convert_pdf(pdf_path)
    except Exception:  # unreadable/encrypted/corrupt: recorded in the manifest, not hidden
        return IngestedDocEntry(
            doc_id=doc_id,
            title=meta.get("title") or stem,
            manufacturer=meta.get("manufacturer"),
            source_pdf=source_pdf,
            source_sha256=sha,
            page_count=0,
            eligible=False,
            ineligible_reason=PDF_READ_ERROR,
            markdown_path=None,
            chunks_path=None,
            card_path=None,
            chunk_count=0,
            table_chunk_count=0,
            card_approx_tokens=0,
            part_numbers=tuple(meta.get("part_numbers") or [stem.upper()]),
            aliases=tuple(meta.get("aliases") or []),
            variants=tuple(meta.get("variants") or []),
        )

    chunks = chunk_pages(doc_id, pages)
    hint_title, hint_summary = _first_page_hints(pages, stem)
    title = meta.get("title") or hint_title
    part_numbers = tuple(meta.get("part_numbers") or [stem.upper()])
    aliases = tuple(meta.get("aliases") or [])
    variants = tuple(meta.get("variants") or [])
    summary = _drop_stale_sentences(meta["summary"]) if meta.get("summary") else hint_summary
    card = build_card(
        doc_id=doc_id,
        title=title,
        manufacturer=meta.get("manufacturer"),
        part_numbers=part_numbers,
        aliases=aliases,
        variants=variants,
        summary=summary,
        page_count=len(pages),
        chunks=chunks,
    )

    md_path = output_dir / f"{stem}.md"
    chunks_path = output_dir / f"{stem}.chunks.json"
    card_path = output_dir / f"{stem}.card.md"
    _write_text(md_path, build_markdown(pages, fallback_pages))
    _write_json(chunks_path, [c.model_dump() for c in chunks])
    _write_text(card_path, card)

    return IngestedDocEntry(
        doc_id=doc_id,
        title=title,
        manufacturer=meta.get("manufacturer"),
        source_pdf=source_pdf,
        source_sha256=sha,
        page_count=len(pages),
        eligible=True,
        ineligible_reason=None,
        markdown_path=_rel(md_path, project_root),
        chunks_path=_rel(chunks_path, project_root),
        card_path=_rel(card_path, project_root),
        chunk_count=len(chunks),
        table_chunk_count=sum(c.has_table for c in chunks),
        card_approx_tokens=max(1, len(card) // 4),
        part_numbers=part_numbers,
        aliases=aliases,
        variants=variants,
        fallback_pages=tuple(fallback_pages),
    )


def _remove_stale_files(output_dir: Path, stems: set[str]) -> None:
    for pattern, suffix in (("*.chunks.json", ".chunks.json"), ("*.card.md", ".card.md"), ("*.md", ".md")):
        for path in output_dir.glob(pattern):
            if pattern == "*.md" and path.name.endswith(".card.md"):
                continue
            if path.name[: -len(suffix)] not in stems:
                path.unlink()


def ingest_all(data_dir: Path, output_dir: Path, project_root: Path) -> IngestionManifest:
    """Ingest every ``<data_dir>/datasheets/*.pdf`` into ``output_dir`` and write the manifest."""
    output_dir.mkdir(parents=True, exist_ok=True)
    catalog = _load_catalog(data_dir)
    pdfs = sorted((data_dir / "datasheets").glob("*.pdf"), key=lambda p: p.stem)

    entries = [_ingest_one(pdf, output_dir, project_root, catalog) for pdf in pdfs]
    entries.sort(key=lambda e: e.doc_id)
    _remove_stale_files(output_dir, {pdf.stem for pdf in pdfs})

    manifest = IngestionManifest(documents=tuple(entries))
    _write_text(output_dir / "manifest.json", manifest.model_dump_json(indent=2) + "\n")
    return manifest
