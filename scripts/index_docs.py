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


def build_entry(
    path: Path,
    doc_id: str,
    doc_type: str,
    project_root: Path,
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    is_pdf = path.suffix == ".pdf"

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
