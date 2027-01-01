"""Generate `<stem>.embeddings.json` for every ingested datasheet (offline input, one API pass).

Usage:
    .venv/Scripts/python.exe -m scripts.embed_datasheets --dry-run
    .venv/Scripts/python.exe -m scripts.embed_datasheets            # live OpenAI embeddings calls
    .venv/Scripts/python.exe -m scripts.embed_datasheets --force
"""

import argparse
import json
import math
from pathlib import Path

from src.v4.ingestion import ChunkRecord, IngestedDocEntry, load_manifest
from src.v4.retriever import (
    DEFAULT_EMBEDDING_DIMENSIONS,
    DEFAULT_EMBEDDING_MODEL,
    EmbeddingChunk,
    EmbeddingIndex,
    chunk_embedding_text,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INGESTED_DIR = PROJECT_ROOT / "data" / "ingested"
BATCH_SIZE = 64


def _chunks_file(ingested_dir: Path, entry: IngestedDocEntry) -> Path:
    return ingested_dir / Path(entry.chunks_path).name


def _embeddings_file(ingested_dir: Path, entry: IngestedDocEntry) -> Path:
    return ingested_dir / (Path(entry.chunks_path).name.removesuffix(".chunks.json") + ".embeddings.json")


def _is_up_to_date(path: Path, entry: IngestedDocEntry, model: str, dimensions: int) -> bool:
    if not path.exists():
        return False
    try:
        existing = EmbeddingIndex.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError:
        return False
    return (existing.source_sha256, existing.model, existing.dimensions) == (entry.source_sha256, model, dimensions)


def _normalize(vector: list[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return tuple(round(x / norm, 6) for x in vector)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ingested-dir", type=Path, default=DEFAULT_INGESTED_DIR)
    parser.add_argument("--model", default=DEFAULT_EMBEDDING_MODEL)
    parser.add_argument("--dimensions", type=int, default=DEFAULT_EMBEDDING_DIMENSIONS)
    parser.add_argument("--force", action="store_true", help="re-embed even if the file is up to date")
    parser.add_argument("--dry-run", action="store_true", help="no API calls; print what would be embedded")
    args = parser.parse_args()

    manifest = load_manifest(args.ingested_dir / "manifest.json")
    client = None
    total_tokens = 0

    for entry in manifest.documents:
        if not entry.eligible or entry.chunks_path is None:
            print(f"{entry.doc_id:<22} skipped (ineligible: {entry.ineligible_reason})")
            continue
        out_path = _embeddings_file(args.ingested_dir, entry)
        if not args.force and _is_up_to_date(out_path, entry, args.model, args.dimensions):
            print(f"{entry.doc_id:<22} skipped (embeddings up to date)")
            continue

        raw = json.loads(_chunks_file(args.ingested_dir, entry).read_text(encoding="utf-8"))
        chunks = [ChunkRecord.model_validate(item) for item in raw]
        texts = [chunk_embedding_text(c) for c in chunks]
        est_tokens = sum(max(1, len(t) // 4) for t in texts)
        total_tokens += est_tokens

        if args.dry_run:
            print(f"{entry.doc_id:<22} would embed {len(chunks):>4} chunks (~{est_tokens} tokens)")
            continue

        if client is None:  # lazy: importing config requires OPENAI_API_KEY
            from openai import OpenAI

            from src.config import OPENAI_API_KEY

            client = OpenAI(api_key=OPENAI_API_KEY)

        vectors: list[tuple[float, ...]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            response = client.embeddings.create(
                model=args.model, input=texts[start : start + BATCH_SIZE], dimensions=args.dimensions
            )
            vectors.extend(_normalize(list(item.embedding)) for item in response.data)

        index = EmbeddingIndex(
            doc_id=entry.doc_id,
            source_sha256=entry.source_sha256,
            model=args.model,
            dimensions=args.dimensions,
            chunks=tuple(EmbeddingChunk(chunk_id=c.chunk_id, vector=v) for c, v in zip(chunks, vectors)),
        )
        out_path.write_bytes((index.model_dump_json() + "\n").encode("utf-8"))
        print(f"{entry.doc_id:<22} wrote {len(chunks):>4} embeddings -> {out_path.name}")

    if args.dry_run:
        print(f"dry run: ~{total_tokens} tokens to embed, 0 API calls made")


if __name__ == "__main__":
    main()
