#The purpose of scripts/index_docs.py is to act as the project's "automated librarian": whenever you add, update, 
# or delete a file in the knowledge directories (safety/, playbooks/, datasheets/), you run this script and it updates 
# data/catalog.json so that it stays in sync with what is actually on disk.
"""Build `data/catalog.json` from the knowledge-base files on disk.

Scans ONLY:
    data/safety/*.md        -> doc_id "safety:<stem>",    doc_type SAFETY_SOP
    data/playbooks/*.md     -> doc_id "playbook:<stem>",  doc_type PLAYBOOK
    data/datasheets/*.pdf   -> doc_id "datasheet:<stem>", doc_type DATASHEET

Everything else in `data/` (for example `eval_cases.json`) is ignored.

The catalog is deterministic: no timestamps and no OpenAI file ids. Hand-curated
fields (title, manufacturer, part_numbers, aliases, variants, summary, triggers)
already present in an existing catalog are preserved on re-runs. Entries whose
source file no longer exists are removed.

Usage:
    .venv/Scripts/python.exe -m scripts.index_docs
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from pypdf import PdfReader

SCHEMA_VERSION = 1
MAX_PDF_PAGES = 35

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_CATALOG_PATH = DEFAULT_DATA_DIR / "catalog.json"

# (sub-directory of data/, file suffix, doc_id prefix, doc_type)
SOURCES = [
    ("safety", ".md", "safety", "SAFETY_SOP"),
    ("playbooks", ".md", "playbook", "PLAYBOOK"),
    ("datasheets", ".pdf", "datasheet", "DATASHEET"),
]

# Fields a human may curate in catalog.json; a re-run never overwrites them.
MANUAL_FIELDS = ("title", "manufacturer", "part_numbers", "aliases", "variants", "summary", "triggers")


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def markdown_title(path: Path) -> str:
    """First `# ` heading of a Markdown file, falling back to the filename stem."""
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.lstrip("﻿").rstrip()
            if line.startswith("# "):
                title = line[2:].strip()
                if title:
                    return title
    return path.stem

# Extracts the default title from a Markdown file by scanning line by line
# for the first non-empty H1 heading (`# `), stripping any UTF-8 BOM and
# trailing whitespace; falls back to the filename stem if none is found.


def inspect_pdf(path: Path) -> tuple[int | None, str | None]:
    """Return (page_count, ineligible_reason). The reason is None for an eligible PDF."""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("PDF is encrypted and the empty password was rejected")
        page_count = len(reader.pages)
    except Exception as exc:  # noqa: BLE001 - any parser failure is reported, never hidden
        print(f"WARNING: cannot read {path.name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None, "PDF_READ_ERROR"

    if page_count > MAX_PDF_PAGES:
        print(
            f"WARNING: {path.name} has {page_count} pages (max {MAX_PDF_PAGES}); "
            "marked ineligible.",
            file=sys.stderr,
        )
        return page_count, f"EXCEEDS_MAX_PAGES_{MAX_PDF_PAGES}"
    return page_count, None

# Validates a PDF file by attempting to open it (handling empty-password
# permission locks), counting its pages, and enforcing MAX_PDF_PAGES.
# Returns (page_count, ineligible_reason), where ineligible_reason is None
# if the PDF is readable and within the page limit; errors are logged to stderr.

def build_entry(
    path: Path,
    doc_id: str,
    doc_type: str,
    project_root: Path,
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    is_pdf = path.suffix.lower() == ".pdf"

    page_count: int | None = None
    ineligible_reason: str | None = None
    if is_pdf:
        page_count, ineligible_reason = inspect_pdf(path)

    # Defaults for a document the catalog has not seen before.
    fields: dict[str, Any] = {
        "title": path.stem if is_pdf else markdown_title(path),
        "manufacturer": None,
        "part_numbers": [path.stem] if is_pdf else [],  # makes a new PDF discoverable at once
        "aliases": [],
        "variants": [],
        "summary": "",
        "triggers": [],
    }
    if existing is not None:
        for name in MANUAL_FIELDS:
            if name in existing:
                fields[name] = existing[name]

    return {
        "doc_id": doc_id,
        "doc_type": doc_type,
        "title": fields["title"],
        "manufacturer": fields["manufacturer"],
        "relative_path": path.relative_to(project_root).as_posix(),
        "sha256": sha256_of(path),
        "page_count": page_count,
        "eligible": ineligible_reason is None,
        "ineligible_reason": ineligible_reason,
        "summary": fields["summary"],
        "triggers": fields["triggers"],
        "part_numbers": fields["part_numbers"],
        "aliases": fields["aliases"],
        "variants": fields["variants"],
    }

# Builds a single catalog entry dictionary for one document on disk.
# Recomputes technical metadata (relative path, sha256, PDF page count, and
# eligibility) on every run while preserving any hand-curated fields listed
# in MANUAL_FIELDS from an existing catalog entry.

# The role of build_entry is to build the catalog metadata entry for a single file — recalculating all technical data from
#  disk while preserving the manual fields that were already defined for it previously.


def load_existing(catalog_path: Path) -> dict[str, dict[str, Any]]:
    """Existing entries by doc_id. A broken catalog is an error: never overwrite curated data."""
    if not catalog_path.exists():
        return {}
    with open(catalog_path, encoding="utf-8") as f:
        try:
            catalog = json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{catalog_path} is not valid JSON: {exc}") from exc
    if catalog.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"{catalog_path} has schema_version {catalog.get('schema_version')!r}, "
            f"expected {SCHEMA_VERSION}."
        )
    return {doc["doc_id"]: doc for doc in catalog.get("documents", [])}

# Loads an existing catalog.json into a {doc_id: entry} lookup dict so manual
# fields can be preserved on re-runs. Returns {} if no catalog exists yet, and
# raises ValueError on invalid JSON or mismatched schema_version to avoid
# silently overwriting hand-curated metadata.

# The purpose of load_existing is to load the existing catalog.json before the script rewrites it, 
# so you don't lose what you manually edited in it.

def build_catalog(
    data_dir: Path, catalog_path: Path, project_root: Path | None = None
) -> dict[str, Any]:
    """Scan `data_dir`, write `catalog_path`, and return the catalog dict."""
    data_dir = Path(data_dir)
    catalog_path = Path(catalog_path)
    project_root = Path(project_root) if project_root is not None else data_dir.parent

    existing = load_existing(catalog_path)

    documents = []
    for subdir, suffix, prefix, doc_type in SOURCES:
        folder = data_dir / subdir
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob(f"*{suffix}")):
            if not path.is_file():
                continue
            doc_id = f"{prefix}:{path.stem}"
            documents.append(build_entry(path, doc_id, doc_type, project_root, existing.get(doc_id)))
    documents.sort(key=lambda doc: doc["doc_id"])

    for stale_id in sorted(set(existing) - {doc["doc_id"] for doc in documents}):
        print(f"Removed stale catalog entry (file missing): {stale_id}")

    catalog = {"schema_version": SCHEMA_VERSION, "documents": documents}
    text = json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    with open(catalog_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return catalog


# Orchestrates a full deterministic rebuild of catalog.json: loads existing
# manual metadata, scans the configured SOURCES folders, drops entries for
# missing files, writes normalized UTF-8/LF JSON to disk, and returns the dict.

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Index knowledge-base documents into catalog.json.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Path to data/.")
    parser.add_argument(
        "--catalog",
        type=Path,
        default=None,
        help="Catalog output path (default: <data-dir>/catalog.json).",
    )
    return parser.parse_args(argv)

# Parses CLI flags into an argparse.Namespace with `data_dir` and `catalog` Paths.
# Accepts an optional `argv` list (defaulting to sys.argv when None) so tests
# can invoke the CLI parser directly without patching sys.argv.

#The purpose of parse_args is to read the command-line options (flags) you typed in the terminal when running the script
#  — --data-dir and --catalog — and return them in a single structured object.

def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    catalog_path = args.catalog if args.catalog is not None else args.data_dir / "catalog.json"
    catalog = build_catalog(args.data_dir, catalog_path)

    documents = catalog["documents"]
    ineligible = [doc for doc in documents if not doc["eligible"]]
    print(f"Indexed {len(documents)} documents ({len(ineligible)} ineligible) -> {catalog_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# CLI entry point: parses command-line flags, resolves the default catalog path
# inside data_dir if --catalog was omitted, runs build_catalog(), prints a brief
# summary to stdout, and returns exit code 0 on success.

# main is the entry point of the script