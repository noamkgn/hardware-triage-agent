"""Ingest every datasheet PDF into Markdown, chunks, and Component Cards (offline).

Usage:
    .venv/Scripts/python.exe -m scripts.ingest_datasheets
    .venv/Scripts/python.exe -m scripts.ingest_datasheets --data-dir data --output-dir data/ingested
"""

import argparse
from pathlib import Path

from src.v4.ingestion import ingest_all

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_OUTPUT_DIR = DEFAULT_DATA_DIR / "ingested"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()

    manifest = ingest_all(args.data_dir, args.output_dir, PROJECT_ROOT)

    print(f"{'doc_id':<22} {'pages':>5} {'chunks':>6} {'table_chunks':>12} {'card_tokens':>11} {'eligible':>8}")
    for doc in manifest.documents:
        print(
            f"{doc.doc_id:<22} {doc.page_count:>5} {doc.chunk_count:>6} "
            f"{doc.table_chunk_count:>12} {doc.card_approx_tokens:>11} {str(doc.eligible):>8}"
        )
        if not doc.eligible:
            print(f"  ! {doc.doc_id} skipped: {doc.ineligible_reason}")


if __name__ == "__main__":
    main()
