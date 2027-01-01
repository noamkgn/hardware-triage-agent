"""Deterministic hybrid retriever over ingested datasheet chunks (v4).

Signals, all pure standard library:
    * Okapi BM25 over a hardware-aware tokenizer (always available).
    * Dense cosine similarity over precomputed embeddings (optional).
Both rankings are merged with Reciprocal Rank Fusion. If dense retrieval is not
possible for any reason, the result falls back to BM25 and says why in
`RetrievalResult.fallback_reason`; nothing is hidden.
"""

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from src.v4.ingestion import ChunkRecord, IngestedDocEntry

EMBEDDINGS_SCHEMA_VERSION = 1
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_EMBEDDING_DIMENSIONS = 512

BM25_K1 = 1.5
BM25_B = 0.75
DEFAULT_RRF_K = 15
DEFAULT_TOP_K = 10
DEFAULT_MAX_TOKENS = 2400
SECTION_TITLE_WEIGHT = 2  # the section title's tokens are repeated this many times

EmbedQuery = Callable[[str], Sequence[float]]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RetrievedChunk(_Strict):
    chunk: ChunkRecord
    rank: int  # 1-based position in the returned selection
    score: float  # RRF score in hybrid mode, raw BM25 score otherwise
    bm25_rank: int | None
    dense_rank: int | None


class RetrievalResult(_Strict):
    doc_id: str
    query: str
    mode: Literal["hybrid", "bm25_only", "bm25_fallback"]
    chunks: tuple[RetrievedChunk, ...]
    total_approx_tokens: int
    fallback_reason: str | None = None


class EmbeddingChunk(_Strict):
    chunk_id: str
    vector: tuple[float, ...]


class EmbeddingIndex(_Strict):
    schema_version: int = EMBEDDINGS_SCHEMA_VERSION
    doc_id: str
    source_sha256: str
    model: str
    dimensions: int
    chunks: tuple[EmbeddingChunk, ...]


# --------------------------------------------------------------------------- #
# Tokenizer
# --------------------------------------------------------------------------- #

# Small and safe on purpose: words like in/out/on/off/low/high/no/not/min/max/up/down stay.
STOPWORDS = frozenset(
    "the a an is are was were be of to for with that this it we our you your can what which "
    "how does do should as at by from and or after before while when if".split()
)

_TAG_RE = re.compile(r"<[^>]+>")
_DASHES = str.maketrans({"‐": "-", "‑": "-", "–": "-", "—": "-", "−": "-", "\u00b5": "u", "\u03bc": "u", "\u00b2": "2", "\u03a9": "ohm", "\u2126": "ohm"})
_I2C_RE = re.compile(r"\bi\s*2\s*c\b")
# Hex literal, or a word/number (optionally with one decimal part) joined by - / _ into a compound.
_TOKEN_RE = re.compile(
    r"0x[0-9a-f]+\b"
    r"|[a-z0-9]+(?:\.[0-9]+)?(?:[-/_][a-z0-9]+(?:\.[0-9]+)?)*"
)


def _expand_hyphenated(word: str) -> list[str]:
    parts = re.split(r"[-_]", word)
    return [word] if len(parts) == 1 else ["".join(parts), *parts]


def _expand_compound(word: str) -> list[str]:
    """`sot-23/sc-70` -> sot23sc70, sot23, sot, 23, sc70, sc, 70 (joined form plus parts)."""
    segments = word.split("/")
    expanded = [re.sub(r"[-/_]", "", word)] if len(segments) > 1 else []
    for segment in segments:
        expanded.extend(_expand_hyphenated(segment))
    return expanded


def tokenize_hardware(text: str) -> list[str]:
    """Lowercase tokens that keep hardware meaning.

    * ``I²C`` / ``I<sup>2</sup> C`` -> ``i2c``; ``µ``/``μ`` -> ``u``; Unicode dashes -> ``-``.
    * Decimals (``4.75``) and hex (``0x70``) stay whole; trailing sentence periods are dropped.
    * Compounds emit the joined form and the parts: ``SOT-23`` -> ``sot23 sot 23``.
    """
    text = _TAG_RE.sub(" ", text).replace("*", " ").translate(_DASHES).lower()
    text = _I2C_RE.sub("i2c", text)
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(text):
        tokens.extend(t for t in _expand_compound(match.group()) if t and t not in STOPWORDS)
    return tokens


# --------------------------------------------------------------------------- #
# Okapi BM25
# --------------------------------------------------------------------------- #

def chunk_bm25_tokens(chunk: ChunkRecord) -> list[str]:
    """Section title (weighted) plus body text."""
    return tokenize_hardware(chunk.section_title) * SECTION_TITLE_WEIGHT + tokenize_hardware(chunk.text)


def bm25_scores(chunks: Sequence[ChunkRecord], query: str) -> dict[str, float]:
    """BM25 score per chunk_id for chunks with a score > 0 (non-matching chunks are omitted)."""
    query_terms = sorted(set(tokenize_hardware(query)))
    if not chunks or not query_terms:
        return {}
    doc_terms = {c.chunk_id: Counter(chunk_bm25_tokens(c)) for c in chunks}
    lengths = {cid: sum(tf.values()) for cid, tf in doc_terms.items()}
    avg_len = (sum(lengths.values()) / len(chunks)) or 1.0
    n_docs = len(chunks)

    scores: dict[str, float] = {}
    for term in query_terms:
        df = sum(1 for tf in doc_terms.values() if term in tf)
        if df == 0:
            continue
        idf = math.log(1 + (n_docs - df + 0.5) / (df + 0.5))
        for cid, tf in doc_terms.items():
            freq = tf.get(term, 0)
            if freq:
                norm = freq + BM25_K1 * (1 - BM25_B + BM25_B * lengths[cid] / avg_len)
                scores[cid] = scores.get(cid, 0.0) + idf * freq * (BM25_K1 + 1) / norm
    return {cid: s for cid, s in scores.items() if s > 0}


# --------------------------------------------------------------------------- #
# Dense similarity and fusion
# --------------------------------------------------------------------------- #

def chunk_embedding_text(chunk: ChunkRecord) -> str:
    """The exact text embedded for a chunk (shared by the embedding CLI and tests)."""
    return f"{chunk.section_title}\n\n{chunk.text}"


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity; 0.0 when either vector has zero norm."""
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (norm_a * norm_b)


def _ranks(scores: dict[str, float]) -> dict[str, int]:
    """1-based ranks, best score first, ties broken by chunk_id."""
    ordered = sorted(scores, key=lambda cid: (-scores[cid], cid))
    return {cid: i for i, cid in enumerate(ordered, start=1)}


def rank_chunks(
    chunks: Sequence[ChunkRecord],
    query: str,
    *,
    index: EmbeddingIndex | None = None,
    query_vector: Sequence[float] | None = None,
    rrf_k: int = DEFAULT_RRF_K,
) -> list[RetrievedChunk]:
    """Full ranking (no budget). Only chunks with at least one positive signal appear.

    With `index` and `query_vector` the order is RRF of BM25 and dense ranks; otherwise
    it is BM25 only. `rank` here is the position in this full ordering.
    """
    bm25 = bm25_scores(chunks, query)
    bm25_rank = _ranks(bm25)
    by_id = {c.chunk_id: c for c in chunks}

    if index is None or query_vector is None:
        ordered = sorted(bm25, key=lambda cid: (-bm25[cid], cid))
        return [
            RetrievedChunk(chunk=by_id[cid], rank=i, score=bm25[cid], bm25_rank=bm25_rank[cid], dense_rank=None)
            for i, cid in enumerate(ordered, start=1)
        ]

    dense = {ec.chunk_id: cosine_similarity(query_vector, ec.vector) for ec in index.chunks}
    dense = {cid: s for cid, s in dense.items() if s > 0 and cid in by_id}
    dense_rank = _ranks(dense)

    fused: dict[str, float] = {}
    for cid in set(bm25_rank) | set(dense_rank):
        fused[cid] = (1 / (rrf_k + bm25_rank[cid]) if cid in bm25_rank else 0.0) + (
            1 / (rrf_k + dense_rank[cid]) if cid in dense_rank else 0.0
        )
    ordered = sorted(fused, key=lambda cid: (-fused[cid], cid))
    return [
        RetrievedChunk(
            chunk=by_id[cid], rank=i, score=fused[cid], bm25_rank=bm25_rank.get(cid), dense_rank=dense_rank.get(cid)
        )
        for i, cid in enumerate(ordered, start=1)
    ]


def select_within_budget(ranked: Sequence[RetrievedChunk], top_k: int, max_tokens: int) -> list[RetrievedChunk]:
    """Take up to `top_k` chunks in rank order within `max_tokens`.

    The #1 chunk is always admitted, even if it alone exceeds the budget (a large atomic
    table must not be dropped). Later chunks that do not fit are skipped, smaller ones may follow.
    """
    selected: list[RetrievedChunk] = []
    total = 0
    for candidate in ranked:
        if len(selected) >= top_k:
            break
        tokens = candidate.chunk.approx_tokens
        if selected and total + tokens > max_tokens:
            continue
        selected.append(candidate)
        total += tokens
    return [item.model_copy(update={"rank": i}) for i, item in enumerate(selected, start=1)]


# --------------------------------------------------------------------------- #
# Loading (with path-traversal protection)
# --------------------------------------------------------------------------- #

def _safe_path(project_root: Path, relative: str) -> Path:
    root = project_root.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Path escapes the project root: {relative!r}")
    return path


def load_doc_chunks(entry: IngestedDocEntry, project_root: Path) -> list[ChunkRecord]:
    if entry.chunks_path is None:
        raise ValueError(f"{entry.doc_id} has no chunks (ineligible: {entry.ineligible_reason})")
    raw = json.loads(_safe_path(project_root, entry.chunks_path).read_text(encoding="utf-8"))
    return [ChunkRecord.model_validate(item) for item in raw]


def load_doc_card(entry: IngestedDocEntry, project_root: Path) -> str:
    if entry.card_path is None:
        raise ValueError(f"{entry.doc_id} has no card (ineligible: {entry.ineligible_reason})")
    return _safe_path(project_root, entry.card_path).read_text(encoding="utf-8")


def embeddings_path(entry: IngestedDocEntry, project_root: Path) -> Path:
    """`<stem>.embeddings.json` next to `<stem>.chunks.json`; IngestedDocEntry is unchanged."""
    if entry.chunks_path is None or not entry.chunks_path.endswith(".chunks.json"):
        raise ValueError(f"{entry.doc_id} has no chunks file to derive an embeddings path from")
    return _safe_path(project_root, entry.chunks_path.removesuffix(".chunks.json") + ".embeddings.json")


def load_embedding_index(
    entry: IngestedDocEntry, chunks: Sequence[ChunkRecord], project_root: Path
) -> EmbeddingIndex:
    """Load and validate the embeddings file. Raises ValueError/OSError describing any problem."""
    path = embeddings_path(entry, project_root)
    index = EmbeddingIndex.model_validate_json(path.read_text(encoding="utf-8"))
    if index.schema_version != EMBEDDINGS_SCHEMA_VERSION:
        raise ValueError(f"unsupported embeddings schema_version {index.schema_version}")
    if index.source_sha256 != entry.source_sha256:
        raise ValueError("embeddings are stale: source_sha256 differs from the manifest")
    if {c.chunk_id for c in index.chunks} != {c.chunk_id for c in chunks}:
        raise ValueError("embeddings chunk_ids do not match the current chunks")
    bad = [c.chunk_id for c in index.chunks if len(c.vector) != index.dimensions]
    if bad:
        raise ValueError(f"vector length differs from dimensions={index.dimensions} for {bad[0]}")
    return index


def make_openai_embedder(
    client: Any,
    model: str = DEFAULT_EMBEDDING_MODEL,
    dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS,
    timeout: float = 15.0,
) -> EmbedQuery:
    """Build an `embed_query` callable around an OpenAI client (the caller owns the client)."""

    def embed(text: str) -> list[float]:
        response = client.embeddings.create(model=model, input=[text], dimensions=dimensions, timeout=timeout)
        return list(response.data[0].embedding)

    return embed


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def retrieve_chunks(
    entry: IngestedDocEntry,
    query: str,
    project_root: Path,
    *,
    embed_query: EmbedQuery | None = None,
    top_k: int = DEFAULT_TOP_K,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    rrf_k: int = DEFAULT_RRF_K,
) -> RetrievalResult:
    """Retrieve the best chunks of one datasheet for `query`.

    `embed_query=None` means BM25 only. If an embedder is given but dense retrieval cannot
    be used (missing/stale/invalid embeddings, dimension mismatch, embedder error) the
    result is BM25 with mode="bm25_fallback" and the reason recorded.
    """
    chunks = load_doc_chunks(entry, project_root)
    mode: Literal["hybrid", "bm25_only", "bm25_fallback"] = "bm25_only"
    fallback_reason: str | None = None
    index: EmbeddingIndex | None = None
    query_vector: Sequence[float] | None = None

    if embed_query is not None:
        try:
            index = load_embedding_index(entry, chunks, project_root)
            query_vector = embed_query(query)
            if len(query_vector) != index.dimensions:
                raise ValueError(f"query vector has {len(query_vector)} dims, index has {index.dimensions}")
            mode = "hybrid"
        except Exception as exc:  # any failure degrades to BM25, with the reason surfaced
            index, query_vector = None, None
            mode = "bm25_fallback"
            fallback_reason = f"{type(exc).__name__}: {exc}"

    ranked = rank_chunks(chunks, query, index=index, query_vector=query_vector, rrf_k=rrf_k)
    selected = select_within_budget(ranked, top_k, max_tokens)
    return RetrievalResult(
        doc_id=entry.doc_id,
        query=query,
        mode=mode,
        chunks=tuple(selected),
        total_approx_tokens=sum(item.chunk.approx_tokens for item in selected),
        fallback_reason=fallback_reason,
    )
