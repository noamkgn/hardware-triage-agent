"""Visual-page support for v4 (Stage 4.1): index, safe PDF path, figure fast-path, PNG rendering.

Everything here is deterministic and offline: no OpenAI call, nothing is written to disk.

    build_visual_index      PDF -> which pages hold figures / diagrams / curves (cached in memory)
    resolve_pdf_path        doc_id -> a PDF path that is guaranteed to stay inside the project root
    extract_explicit_figure_numbers / select_fast_path_pages
                            "see Fig 7" in a user message -> the page(s) to show the model
    render_pdf_pages        selected pages -> PNG data URLs (rendered in memory with pymupdf)

Caption layouts seen in the five real datasheets (checked on the raw pymupdf text lines):
    NXP (lm75b, pca9548a)    "Fig 7." alone on one line, the title on the NEXT line
    Maxim / onsemi           "Figure 4. Driver DC Test Load" on one line
    prose that must NOT count  "Figure 7 shows ...", "Figure 14).", a stray "Figure 23." followed by prose
"""

import base64
import hashlib
import re
from collections.abc import Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal

import pymupdf
from pydantic import BaseModel, ConfigDict, Field

from src.v4.ingestion import IngestionManifest

__all__ = [
    "DEFAULT_VISION_DETAIL",
    "DEFAULT_VISION_DPI",
    "DEFAULT_VISUAL_INDEX_MAX_CHARS",
    "MAX_VISION_PAGES_PER_TURN",
    "DocumentVisualIndex",
    "RenderedPageImage",
    "V4VisionMeta",
    "VisualPageEntry",
    "build_visual_index",
    "clear_visual_index_cache",
    "extract_explicit_figure_numbers",
    "render_pdf_pages",
    "resolve_pdf_path",
    "select_fast_path_pages",
]

DEFAULT_VISION_DPI = 150
DEFAULT_VISION_DETAIL = "high"
MAX_VISION_PAGES_PER_TURN = 2
DEFAULT_VISUAL_INDEX_MAX_CHARS = 1200

ImageDetail = Literal["low", "high", "auto", "original"]

# A heading alone on a page only counts when the page really contains drawings. Text-only pages
# (table of contents, ordering tables) have a handful of table-border strokes at most.
MIN_HEADING_DRAWINGS = 20
MAX_TITLE_CHARS = 50
MAX_LINE_CHARS = 150
MAX_RANGE_SPAN = 10  # "Figs 1-999" must not expand into 999 numbers


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class VisualPageEntry(_Strict):
    """One page that holds a figure, diagram or curve.

    `labels[i]` is the caption title of `figure_numbers[i]` (may be "" when a caption had no title).
    Any labels after those are headings found on the page ("Pin configuration", ...).
    """

    page: int = Field(ge=1)  # 1-indexed
    figure_numbers: tuple[int, ...] = ()
    labels: tuple[str, ...] = ()
    drawing_count: int = 0
    image_count: int = 0


class RenderedPageImage(_Strict):
    doc_id: str
    page: int
    dpi: int
    width: int
    height: int
    png_bytes_len: int
    data_url: str  # "data:image/png;base64,..."


class V4VisionMeta(_Strict):
    """What the vision step did on one turn (for the later TurnRecord/eval telemetry)."""

    triggered: bool = False
    trigger_mode: Literal["none", "fast_path", "tool_pull"] = "none"
    doc_id: str | None = None
    requested_pages: tuple[int, ...] = ()
    rendered_pages: tuple[int, ...] = ()
    dpi: int = DEFAULT_VISION_DPI
    detail: ImageDetail = DEFAULT_VISION_DETAIL
    total_png_bytes: int = 0
    render_latency_ms: float = 0.0
    reason: str | None = None


# --------------------------------------------------------------------------- #
# Prompt listing
# --------------------------------------------------------------------------- #

_BOILERPLATE_RE = re.compile(
    r"package outline|package dimensions|soldering|footprint|temperature profile|mechanical|case outline", re.I
)
_TECHNICAL_RE = re.compile(
    r"block diagram|pin|typical|operating|characteristic|timing|schematic|circuit|waveform|diagram"
    r"|\bvs\b|versus|curve|response|regulator|application",
    re.I,
)


def _entry_line(entry: "VisualPageEntry") -> str:
    """`p.8: Fig 7 - Pass gate ...`. A crowded page keeps every figure number but shortens the last
    titles to a bare `Fig N` (from the end) until the line fits MAX_LINE_CHARS."""
    items: list[tuple[str, str]] = []  # (full text, shortest text)
    for number, title in zip(entry.figure_numbers, entry.labels):
        items.append((f"Fig {number} - {title}" if title else f"Fig {number}", f"Fig {number}"))
    items.extend((label, label) for label in entry.labels[len(entry.figure_numbers):])

    parts = [full for full, _ in items]
    for index in range(len(items) - 1, -1, -1):
        if len(f"p.{entry.page}: " + "; ".join(parts)) <= MAX_LINE_CHARS:
            break
        parts[index] = items[index][1]
    return f"p.{entry.page}: " + "; ".join(parts)


def _priority(line: str) -> int:
    """0 = technical diagrams/curves/timing/pinouts, 1 = other, 2 = package/soldering boilerplate."""
    if _BOILERPLATE_RE.search(line):
        return 2
    return 0 if _TECHNICAL_RE.search(line) else 1


class DocumentVisualIndex(_Strict):
    doc_id: str
    page_count: int
    entries: tuple[VisualPageEntry, ...]

    def resolve_figure_pages(self, figure_numbers: Sequence[int]) -> tuple[int, ...]:
        """Deduplicated pages that carry the given figures, in the order the figures were asked for."""
        pages: list[int] = []
        for number in figure_numbers:
            for entry in self.entries:
                if number in entry.figure_numbers and entry.page not in pages:
                    pages.append(entry.page)
        return tuple(pages)

    def format_for_prompt(self, max_chars: int = DEFAULT_VISUAL_INDEX_MAX_CHARS) -> str:
        """Compact listing, one line per visual page, in page order. Always <= `max_chars`.

        When it does not fit, whole lines are dropped (package outlines and soldering first, then other
        pages) and a final `(+N more visual pages not listed)` line says so. Nothing is cut mid-line.
        """
        if max_chars < 1:
            raise ValueError("max_chars must be >= 1.")
        texts = [(entry.page, _entry_line(entry)) for entry in self.entries]
        lines = [(_priority(text), page, text) for page, text in texts]
        everything = "\n".join(text for _, _, text in lines)
        if len(everything) <= max_chars:
            return everything

        note_room = len("\n(+999 more visual pages not listed)")
        budget = max_chars - note_room
        chosen: set[int] = set()
        used = 0
        for priority, page, text in sorted(lines):
            cost = len(text) + (1 if chosen else 0)
            if used + cost <= budget:
                chosen.add(page)
                used += cost
        kept = [text for _, page, text in sorted(lines, key=lambda item: item[1]) if page in chosen]
        omitted = len(lines) - len(kept)
        note = f"(+{omitted} more visual pages not listed)"
        return ("\n".join([*kept, note]) if kept else note)[:max_chars]


# --------------------------------------------------------------------------- #
# Safe PDF path
# --------------------------------------------------------------------------- #

def resolve_pdf_path(
    doc_id: str,
    manifest: IngestionManifest,
    project_root: Path,
    *,
    verify_sha256: bool = False,
) -> Path:
    """The PDF of an eligible manifest document, guaranteed to lie inside `project_root`.

    Raises ValueError (unknown/ineligible document, absolute path, `..`, escape through a symlink,
    sha256 mismatch) or FileNotFoundError (file missing).
    """
    entry = manifest.get(doc_id)
    if entry is None:
        raise ValueError(f"{doc_id!r} is not in the ingestion manifest.")
    if not entry.eligible:
        raise ValueError(f"{doc_id!r} is not eligible (reason: {entry.ineligible_reason}).")

    source = entry.source_pdf
    posix, windows = PurePosixPath(source), PureWindowsPath(source)
    if posix.is_absolute() or windows.anchor or windows.is_absolute():
        raise ValueError(f"{doc_id}: source_pdf must be a relative path, got {source!r}.")
    if ".." in posix.parts or ".." in windows.parts:
        raise ValueError(f"{doc_id}: source_pdf must not contain '..', got {source!r}.")

    root = Path(project_root).resolve()
    path = (root / source).resolve()  # resolve() follows symlinks, so an escaping link is caught below
    if not path.is_relative_to(root):
        raise ValueError(f"{doc_id}: source_pdf {source!r} escapes the project root.")
    if not path.is_file():
        raise FileNotFoundError(f"{doc_id}: PDF not found at {path}.")

    if verify_sha256:
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != entry.source_sha256:
            raise ValueError(f"{doc_id}: PDF sha256 {actual} differs from the manifest ({entry.source_sha256}).")
    return path


# --------------------------------------------------------------------------- #
# Visual index
# --------------------------------------------------------------------------- #

# "Fig 7." / "Fig. 7." / "Figure 14. Title". The period right after the number is required, which is
# what separates a caption from prose ("Figure 7 shows...", "see Figure 14).").
_CAPTION_RE = re.compile(r"^(?:Fig\.?|Figure)\s*(\d{1,4})\s*\.(.*)$", re.I)
_ANY_FIGURE_START_RE = re.compile(r"^(?:Figs?|Figures?)\b", re.I)
_HEADING_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+)?"
    r"(block diagram|pin configuration|pin assignment|pinout|typical applications?"
    r"|typical operating characteristics|typical operating circuit|timing diagram|timing waveforms"
    r"|functional diagram|simplified schematic)$",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(text.split())


def _short(title: str) -> str:
    return title if len(title) <= MAX_TITLE_CHARS else title[: MAX_TITLE_CHARS - 3].rstrip() + "..."


def _captions(lines: list[str]) -> list[tuple[int, str]]:
    """(figure number, title) for each real caption line; the first caption of a number wins."""
    found: list[tuple[int, str]] = []
    for index, raw in enumerate(lines):
        match = _CAPTION_RE.match(_clean(raw))
        if not match:
            continue
        number, title = int(match.group(1)), _clean(match.group(2))
        if not title:  # NXP layout: the title is on the next non-empty line
            following = next((_clean(x) for x in lines[index + 1:] if x.strip()), "")
            if not following or _ANY_FIGURE_START_RE.match(following) or following.endswith("."):
                continue  # a stray "Figure 12." before a prose sentence, or a bare caption with no title
            title = following
        title = title.rstrip(" ;,:")
        if all(number != seen for seen, _ in found):
            found.append((number, _short(title)))
    return found


def _headings(lines: list[str]) -> list[str]:
    found: list[str] = []
    for raw in lines:
        match = _HEADING_RE.match(_clean(raw).rstrip(":"))
        if match:
            label = match.group(1).capitalize()
            if label not in found:
                found.append(label)
    return found


_INDEX_CACHE: dict[tuple[str, str, int, int], DocumentVisualIndex] = {}


def clear_visual_index_cache() -> None:
    _INDEX_CACHE.clear()


def build_visual_index(doc_id: str, pdf_path: Path) -> DocumentVisualIndex:
    """Index the pages that hold figures, diagrams or curves (cached per file version).

    A page is listed when it has a real figure caption, or a visual heading ("Block diagram",
    "Pin configuration", ...) together with at least MIN_HEADING_DRAWINGS vector drawings.
    `get_images()` is deliberately not used: NXP PDFs are vector-only, and Maxim/onsemi PDFs carry a
    logo image on almost every page.
    """
    path = Path(pdf_path).resolve()
    stat = path.stat()
    key = (doc_id, str(path), stat.st_mtime_ns, stat.st_size)
    cached = _INDEX_CACHE.get(key)
    if cached is not None:
        return cached

    entries: list[VisualPageEntry] = []
    with pymupdf.open(str(path)) as doc:
        page_count = doc.page_count
        for page in doc:
            lines = page.get_text().splitlines()
            captions = _captions(lines)
            drawings = len(page.get_drawings())
            headings = _headings(lines) if drawings >= MIN_HEADING_DRAWINGS else []
            titles = [title.lower() for _, title in captions]
            extra = [h for h in headings if not any(h.lower().rstrip("s") in title for title in titles)]
            if not captions and not extra:
                continue
            entries.append(
                VisualPageEntry(
                    page=page.number + 1,
                    figure_numbers=tuple(number for number, _ in captions),
                    labels=(*(title for _, title in captions), *extra),
                    drawing_count=drawings,
                    image_count=len(page.get_images()),
                )
            )
    index = DocumentVisualIndex(doc_id=doc_id, page_count=page_count, entries=tuple(entries))
    _INDEX_CACHE[key] = index
    return index


# --------------------------------------------------------------------------- #
# Fast-Path: explicit figure references only
# --------------------------------------------------------------------------- #

_NUMBER = r"\d{1,4}\b"
_ITEM = rf"{_NUMBER}(?:\s*[-–—]\s*{_NUMBER})?"
_FIGURE_REF_RE = re.compile(
    rf"\b(?:figs?|figures?)\b\.?\s*({_ITEM}(?:\s*(?:,\s*and|,|and|&)\s*{_ITEM})*)",
    re.IGNORECASE,
)
_RANGE_RE = re.compile(rf"({_NUMBER})\s*[-–—]\s*({_NUMBER})")


def extract_explicit_figure_numbers(user_message: str) -> tuple[int, ...]:
    """Figure numbers named as `Fig 7`, `Fig. 7`, `Figure 14`, `Figs 15-16`, `Figures 15, 16`.

    Case-insensitive, whole words only, deduplicated in order of appearance. Generic words (pin,
    schematic, graph, timing, ...) never trigger. A range wider than MAX_RANGE_SPAN (or reversed)
    is not expanded: only its two ends are kept.
    """
    numbers: list[int] = []

    def add(value: int) -> None:
        if value not in numbers:
            numbers.append(value)

    for reference in _FIGURE_REF_RE.finditer(user_message):
        for item in re.split(r"\s*(?:,\s*and|,|and|&)\s*", reference.group(1), flags=re.IGNORECASE):
            span = _RANGE_RE.fullmatch(item.strip())
            if span is None:
                add(int(item))
                continue
            start, end = int(span.group(1)), int(span.group(2))
            if start <= end and end - start <= MAX_RANGE_SPAN:
                for value in range(start, end + 1):
                    add(value)
            else:
                add(start)
                add(end)
    return tuple(numbers)


def select_fast_path_pages(
    user_message: str,
    visual_index: DocumentVisualIndex,
    *,
    max_pages: int = MAX_VISION_PAGES_PER_TURN,
) -> tuple[int, ...]:
    """Pages of the explicitly named figures that this datasheet really has, at most `max_pages`."""
    if max_pages < 1:
        raise ValueError("max_pages must be >= 1.")
    figures = extract_explicit_figure_numbers(user_message)
    return visual_index.resolve_figure_pages(figures)[:max_pages]


# --------------------------------------------------------------------------- #
# In-memory rendering
# --------------------------------------------------------------------------- #

def render_pdf_pages(
    doc_id: str,
    pdf_path: Path,
    pages: Sequence[int],
    *,
    dpi: int = DEFAULT_VISION_DPI,
    max_pages: int = MAX_VISION_PAGES_PER_TURN,
) -> tuple[RenderedPageImage, ...]:
    """Render 1-indexed pages to PNG data URLs. Nothing touches the disk.

    Validation order: (a) pages not empty, dpi > 0, max_pages >= 1; (b) every element is a real int
    inside 1..page_count (also the ones beyond `max_pages`, so a hallucinated page is never silently
    dropped); (c) duplicates removed, order kept; (d) cut to `max_pages`.
    """
    if not pages:
        raise ValueError("pages cannot be empty.")
    if dpi <= 0:
        raise ValueError(f"dpi must be > 0, got {dpi}.")
    if max_pages < 1:
        raise ValueError(f"max_pages must be >= 1, got {max_pages}.")

    with pymupdf.open(str(pdf_path)) as doc:
        for page in pages:
            if isinstance(page, bool) or not isinstance(page, int):
                raise ValueError(f"Page numbers must be integers, got {page!r}.")
            if not 1 <= page <= doc.page_count:
                raise ValueError(f"Page {page} is outside 1..{doc.page_count} for {doc_id}.")
        selected = list(dict.fromkeys(pages))[:max_pages]

        images: list[RenderedPageImage] = []
        for page_number in selected:
            pixmap = doc[page_number - 1].get_pixmap(dpi=dpi)
            png = pixmap.tobytes("png")
            images.append(
                RenderedPageImage(
                    doc_id=doc_id,
                    page=page_number,
                    dpi=dpi,
                    width=pixmap.width,
                    height=pixmap.height,
                    png_bytes_len=len(png),
                    data_url="data:image/png;base64," + base64.b64encode(png).decode("ascii"),
                )
            )
    return tuple(images)

