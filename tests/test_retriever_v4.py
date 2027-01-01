"""Offline tests for src/v4/retriever.py and scripts/embed_datasheets.py.

No API calls. The recall tests read the generated `data/ingested/*` files and the
benchmark cases in `data/eval_cases_benchmark.json`, with BM25 only and the default retrieval settings (top_k=10, max_tokens=2400).
"""

import json
import re
import sys
from pathlib import Path

import pytest

from scripts import embed_datasheets
from src.v4.ingestion import ChunkRecord, IngestedDocEntry, IngestionManifest, load_manifest
from src.v4.retriever import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_RRF_K,
    DEFAULT_TOP_K,
    EmbeddingChunk,
    EmbeddingIndex,
    bm25_scores,
    chunk_embedding_text,
    cosine_similarity,
    embeddings_path,
    load_doc_card,
    load_doc_chunks,
    rank_chunks,
    retrieve_chunks,
    select_within_budget,
    tokenize_hardware,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SHA = "a" * 64


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def mk_chunk(n: int, title: str, text: str, approx_tokens: int | None = None) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=f"datasheet:t#p1-c{n}",
        doc_id="datasheet:t",
        section_title=title,
        page_start=1,
        page_end=1,
        has_table=False,
        char_count=len(text),
        approx_tokens=approx_tokens if approx_tokens is not None else max(1, len(text) // 4),
        text=text,
    )


def mk_entry(chunks_path: str | None = "data/ingested/t.chunks.json", sha: str = SHA) -> IngestedDocEntry:
    return IngestedDocEntry(
        doc_id="datasheet:t",
        title="T",
        manufacturer=None,
        source_pdf="data/datasheets/t.pdf",
        source_sha256=sha,
        page_count=1,
        eligible=chunks_path is not None,
        ineligible_reason=None if chunks_path else "PDF_READ_ERROR",
        markdown_path=None,
        chunks_path=chunks_path,
        card_path="data/ingested/t.card.md" if chunks_path else None,
        chunk_count=0,
        table_chunk_count=0,
        card_approx_tokens=1,
        part_numbers=("T",),
        aliases=(),
        variants=(),
    )


def write_project(root: Path, chunks: list[ChunkRecord]) -> None:
    out = root / "data" / "ingested"
    out.mkdir(parents=True)
    (out / "t.chunks.json").write_text(json.dumps([c.model_dump() for c in chunks]), encoding="utf-8")
    (out / "t.card.md").write_text("# T card\n", encoding="utf-8")


def write_index(root: Path, chunks: list[ChunkRecord], vectors: list[list[float]], sha: str = SHA) -> None:
    index = EmbeddingIndex(
        doc_id="datasheet:t",
        source_sha256=sha,
        model="fake",
        dimensions=len(vectors[0]),
        chunks=tuple(EmbeddingChunk(chunk_id=c.chunk_id, vector=tuple(v)) for c, v in zip(chunks, vectors)),
    )
    (root / "data" / "ingested" / "t.embeddings.json").write_text(index.model_dump_json(), encoding="utf-8")


@pytest.fixture
def hybrid_project(tmp_path: Path):
    chunks = [
        mk_chunk(1, "Intro", "alpha alpha alpha beta"),
        mk_chunk(2, "Details", "alpha gamma delta epsilon zeta eta theta iota kappa lambda mu"),
        mk_chunk(3, "Other", "unrelated words only here"),
        mk_chunk(4, "Orthogonal", "nothing in common"),
    ]
    write_project(tmp_path, chunks)
    return tmp_path, chunks


# --------------------------------------------------------------------------- #
# Tokenizer
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("I²C", ["i2c"]),
        ("I<sup>**2**</sup> **C-bus", ["i2cbus", "i2c", "bus"]),
        ("SOT-23", ["sot23", "sot", "23"]),
        ("SOT−23/SC−70", ["sot23sc70", "sot23", "sot", "23", "sc70", "sc", "70"]),
        ("RS-485", ["rs485", "rs", "485"]),
        ("active-low", ["activelow", "active", "low"]),
        ("pull-up", ["pullup", "pull", "up"]),
        ("a minimum of 4.7 µF.", ["minimum", "4.7", "uf"]),
        ("2.2 Ω and 4.75 V to 5.25 V.", ["2.2", "ohm", "4.75", "v", "5.25", "v"]),
        ("addresses 0x70 to 0x77", ["addresses", "0x70", "0x77"]),
        ("DE and RE: A0, A1, A2", ["de", "re", "a0", "a1", "a2"]),
        ("in out on off no not min max up down", ["in", "out", "on", "off", "no", "not", "min", "max", "up", "down"]),
        ("the VCC of the GND", ["vcc", "gnd"]),
    ],
)
def test_tokenize_hardware(text: str, expected: list[str]):
    assert tokenize_hardware(text) == expected


def test_micro_sign_variants_are_equivalent():
    assert tokenize_hardware("4.7 µF") == tokenize_hardware("4.7 μF") == tokenize_hardware("4.7 uF")


# --------------------------------------------------------------------------- #
# BM25
# --------------------------------------------------------------------------- #

def test_bm25_ranks_more_relevant_chunk_first_and_omits_zero_scores():
    chunks = [
        mk_chunk(1, "A", "reset reset reset pin"),
        mk_chunk(2, "B", "reset pin description and many other unrelated words follow here"),
        mk_chunk(3, "C", "nothing relevant"),
    ]
    scores = bm25_scores(chunks, "reset")
    assert set(scores) == {chunks[0].chunk_id, chunks[1].chunk_id}
    assert scores[chunks[0].chunk_id] > scores[chunks[1].chunk_id]

    ranked = rank_chunks(chunks, "reset")
    assert [r.bm25_rank for r in ranked] == [1, 2]
    assert all(r.dense_rank is None for r in ranked)


def test_section_title_is_weighted():
    in_title = mk_chunk(1, "Pin description", "filler text about something else entirely")
    in_body = mk_chunk(2, "Other", "filler text about pin description entirely else")
    ranked = rank_chunks([in_body, in_title], "pin description")
    assert ranked[0].chunk.chunk_id == in_title.chunk_id


def test_ties_break_by_chunk_id():
    a, b = mk_chunk(1, "T", "same words"), mk_chunk(2, "T", "same words")
    assert [r.chunk.chunk_id for r in rank_chunks([b, a], "words")] == [a.chunk_id, b.chunk_id]


@pytest.mark.parametrize("query", ["", "   ", "the of and", "zzzqqq"])
def test_empty_or_unmatched_query_returns_no_chunks(tmp_path: Path, query: str):
    write_project(tmp_path, [mk_chunk(1, "A", "reset pin")])
    result = retrieve_chunks(mk_entry(), query, tmp_path)
    assert result.mode == "bm25_only" and result.chunks == () and result.total_approx_tokens == 0
    assert result.fallback_reason is None


# --------------------------------------------------------------------------- #
# Hybrid RRF and fallback
# --------------------------------------------------------------------------- #

QUERY_VECTOR = [1.0, 0.0]
VECTORS = [[0.6, 0.8], [1.0, 0.0], [0.9, 0.1], [0.0, 1.0]]  # cosine: 0.6, 1.0, ~0.99, 0.0


def test_hybrid_rrf_promotes_chunks_strong_in_both_signals(hybrid_project):
    root, chunks = hybrid_project
    write_index(root, chunks, VECTORS)
    result = retrieve_chunks(mk_entry(), "alpha", root, embed_query=lambda q: QUERY_VECTOR)
    assert result.mode == "hybrid" and result.fallback_reason is None

    by_id = {r.chunk.chunk_id: r for r in result.chunks}
    c1, c2, c3, c4 = (by_id.get(c.chunk_id) for c in chunks)
    assert c1.bm25_rank == 1 and c2.bm25_rank == 2  # chunk 1 wins lexically...
    assert c2.dense_rank == 1                        # ...chunk 2 wins densely
    assert result.chunks[0].chunk.chunk_id == chunks[1].chunk_id  # strong in both beats best in one
    assert result.chunks[0].score == pytest.approx(1 / (DEFAULT_RRF_K + 2) + 1 / (DEFAULT_RRF_K + 1))
    # A chunk with BM25 score 0 gets no BM25 rank and no BM25 contribution.
    assert c3 is not None
    assert c3.bm25_rank is None and c3.dense_rank is not None
    assert c3.score == pytest.approx(1 / (DEFAULT_RRF_K + c3.dense_rank))
    assert c4 is None  # no lexical match and zero cosine: never returned
    assert [r.rank for r in result.chunks] == list(range(1, len(result.chunks) + 1))


def test_retrieval_defaults_and_explicit_rrf_k(hybrid_project):
    assert (DEFAULT_RRF_K, DEFAULT_TOP_K, DEFAULT_MAX_TOKENS) == (15, 10, 2400)
    root, chunks = hybrid_project
    write_index(root, chunks, VECTORS)
    result = retrieve_chunks(mk_entry(), "alpha", root, embed_query=lambda q: QUERY_VECTOR, rrf_k=60)
    assert result.chunks[0].score == pytest.approx(1 / 62 + 1 / 61)


def test_fallback_when_embeddings_file_is_missing(hybrid_project):
    root, _ = hybrid_project
    result = retrieve_chunks(mk_entry(), "alpha", root, embed_query=lambda q: QUERY_VECTOR)
    assert result.mode == "bm25_fallback" and result.fallback_reason
    assert result.chunks and all(r.dense_rank is None for r in result.chunks)


def test_fallback_when_embeddings_are_stale(hybrid_project):
    root, chunks = hybrid_project
    write_index(root, chunks, VECTORS, sha="b" * 64)
    result = retrieve_chunks(mk_entry(), "alpha", root, embed_query=lambda q: QUERY_VECTOR)
    assert result.mode == "bm25_fallback" and "stale" in result.fallback_reason


def test_fallback_when_chunk_ids_differ(hybrid_project):
    root, chunks = hybrid_project
    write_index(root, chunks[:2], VECTORS[:2])
    result = retrieve_chunks(mk_entry(), "alpha", root, embed_query=lambda q: QUERY_VECTOR)
    assert result.mode == "bm25_fallback" and "chunk_ids" in result.fallback_reason


def test_fallback_when_query_dimensions_mismatch(hybrid_project):
    root, chunks = hybrid_project
    write_index(root, chunks, VECTORS)
    result = retrieve_chunks(mk_entry(), "alpha", root, embed_query=lambda q: [1.0, 0.0, 0.0])
    assert result.mode == "bm25_fallback" and "dims" in result.fallback_reason


def test_fallback_when_embedder_raises(hybrid_project):
    root, chunks = hybrid_project
    write_index(root, chunks, VECTORS)

    def boom(query: str) -> list[float]:
        raise RuntimeError("embeddings API timed out")

    result = retrieve_chunks(mk_entry(), "alpha", root, embed_query=boom)
    assert result.mode == "bm25_fallback"
    assert "RuntimeError" in result.fallback_reason and "timed out" in result.fallback_reason
    assert result.chunks[0].chunk.chunk_id == chunks[0].chunk_id  # plain BM25 order


def test_cosine_guards_zero_norm_vectors():
    assert cosine_similarity([0.0, 0.0], [1.0, 2.0]) == 0.0
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)


def test_embedding_text_and_path_helpers():
    chunk = mk_chunk(1, "Pin description", "body")
    assert chunk_embedding_text(chunk) == "Pin description\n\nbody"
    assert embeddings_path(mk_entry(), Path("/root")).name == "t.embeddings.json"


# --------------------------------------------------------------------------- #
# Budget and loaders
# --------------------------------------------------------------------------- #

def test_budget_always_admits_rank_one_and_skips_what_does_not_fit():
    chunks = [
        mk_chunk(1, "T", "word word word", approx_tokens=900),
        mk_chunk(2, "T", "word word", approx_tokens=300),
        mk_chunk(3, "T", "word", approx_tokens=50),
    ]
    ranked = rank_chunks(chunks, "word")
    picked = select_within_budget(ranked, top_k=6, max_tokens=100)
    assert [p.chunk.approx_tokens for p in picked] == [900]  # oversized #1 is still admitted
    picked = select_within_budget(ranked, top_k=6, max_tokens=1000)
    assert sum(p.chunk.approx_tokens for p in picked) <= 1000 or len(picked) == 1
    assert [p.rank for p in picked] == list(range(1, len(picked) + 1))
    assert len(select_within_budget(ranked, top_k=1, max_tokens=10_000)) == 1


def test_retrieve_respects_token_budget(tmp_path: Path):
    chunks = [mk_chunk(i, "T", "word " * 40, approx_tokens=200) for i in range(1, 9)]
    write_project(tmp_path, chunks)
    result = retrieve_chunks(mk_entry(), "word", tmp_path, top_k=6, max_tokens=500)
    assert result.total_approx_tokens == sum(r.chunk.approx_tokens for r in result.chunks) <= 500


def test_loaders_reject_path_traversal(tmp_path: Path):
    write_project(tmp_path, [mk_chunk(1, "A", "x")])
    assert load_doc_card(mk_entry(), tmp_path) == "# T card\n"
    assert len(load_doc_chunks(mk_entry(), tmp_path)) == 1
    with pytest.raises(ValueError, match="escapes"):
        load_doc_chunks(mk_entry("../outside.chunks.json"), tmp_path)
    with pytest.raises(ValueError, match="escapes"):
        load_doc_card(mk_entry().model_copy(update={"card_path": "../../secret.md"}), tmp_path)
    with pytest.raises(ValueError, match="no chunks"):
        load_doc_chunks(mk_entry(None), tmp_path)


# --------------------------------------------------------------------------- #
# scripts/embed_datasheets.py --dry-run
# --------------------------------------------------------------------------- #

def test_embed_cli_dry_run_is_offline(tmp_path: Path, monkeypatch, capsys):
    write_project(tmp_path, [mk_chunk(1, "A", "reset pin " * 20)])
    manifest = IngestionManifest(documents=(mk_entry(),))
    (tmp_path / "data" / "ingested" / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["embed", "--dry-run", "--ingested-dir", str(tmp_path / "data" / "ingested")])
    embed_datasheets.main()
    out = capsys.readouterr().out
    assert "would embed" in out and "0 API calls" in out
    assert not list((tmp_path / "data" / "ingested").glob("*.embeddings.json"))


REAL_STEMS = ("lm75b", "max485", "max809", "ncp1117", "pca9548a")


def _real_dry_run_lines(monkeypatch, capsys, *flags: str) -> dict[str, str]:
    """Run the embed CLI dry run on the real ingested data; return the output line per datasheet."""
    monkeypatch.setattr(sys, "argv", ["embed", "--dry-run", *flags])
    embed_datasheets.main()
    lines = capsys.readouterr().out.splitlines()
    return {stem: next(line for line in lines if line.startswith(f"datasheet:{stem} ")) for stem in REAL_STEMS}


def test_embed_cli_dry_run_skips_up_to_date_real_embeddings(monkeypatch, capsys):
    before = sorted((PROJECT_ROOT / "data" / "ingested").glob("*.embeddings.json"))
    assert len(before) == 5  # committed, up to date
    lines = _real_dry_run_lines(monkeypatch, capsys)
    assert all("skipped" in line and "would embed" not in line for line in lines.values())
    assert sorted((PROJECT_ROOT / "data" / "ingested").glob("*.embeddings.json")) == before


def test_embed_cli_dry_run_force_would_embed_all_real_datasheets(monkeypatch, capsys):
    lines = _real_dry_run_lines(monkeypatch, capsys, "--force")
    assert all("would embed" in line and "skipped" not in line for line in lines.values())


# --------------------------------------------------------------------------- #
# Real-datasheet BM25 recall (default top_k=10, max_tokens=2400, no API)
# --------------------------------------------------------------------------- #

MANIFEST = load_manifest(PROJECT_ROOT / "data" / "ingested" / "manifest.json")
CASES = {c["id"]: c for c in json.loads((PROJECT_ROOT / "data" / "eval_cases_benchmark.json").read_text(encoding="utf-8"))}


def _retrieve(doc_id: str, query: str):
    result = retrieve_chunks(MANIFEST.get(doc_id), query, PROJECT_ROOT)
    assert result.mode == "bm25_only" and result.chunks
    assert len(result.chunks) <= DEFAULT_TOP_K and result.total_approx_tokens <= DEFAULT_MAX_TOKENS
    assert all(r.chunk.doc_id == doc_id for r in result.chunks)
    return "\n".join(r.chunk.text for r in result.chunks)


def _turn(case_id: str, index: int) -> str:
    return CASES[case_id]["turns"][index]["message"]


def _assert_facts(text: str, facts: dict[str, str]) -> None:
    missing = [name for name, pattern in facts.items() if not re.search(pattern, text)]
    assert not missing, f"facts not retrieved: {missing}"


def test_recall_pca9548a_turn1():
    text = _retrieve("datasheet:pca9548a", _turn("bm_pca9548a_4turns", 0))
    _assert_facts(
        text,
        {
            "RESET pin 3 (SO24) / 24 (HVQFN24)": r"\|RESET\|3\|24\|",
            # the PDF only draws the address as bits; 0x70-0x77 is never printed
            "address bits 1 1 1 0 A2 A1 A0": r"1 1 1 0 A2 A1 A0",
            "active LOW reset": r"(?i)active[\s-]?low",
            "pull-up / VDD": r"(?i)pull-?up|\bVDD\b",
        },
    )


def test_recall_ncp1117_turn1():
    text = _retrieve("datasheet:ncp1117", _turn("bm_ncp1117_table_followup", 0))
    _assert_facts(
        text,
        {
            "4.7 µF minimum": r"4\.7\s*µF",
            "33 mΩ ESR lower": r"33\s*mΩ",
            "2.2 Ω ESR upper": r"2\.2\s*Ω",
            "20 V input max": r"\|Vin\|20\||20 V input",
        },
    )


def test_recall_ncp1117_turn2_ripple_followup():
    # Turn 2 expects no text facts; the relevant datasheet content is the output-capacitor requirement.
    text = _retrieve("datasheet:ncp1117", _turn("bm_ncp1117_table_followup", 1))
    _assert_facts(text, {"output capacitor requirement": r"4\.7\s*µF", "ESR": r"ESR"})


def test_recall_max809_turn1_pinout_and_polarity():
    text = _retrieve("datasheet:max809", _turn("bm_max809_pinout_trap", 0))
    _assert_facts(
        text,
        {
            "pin 1 GND": r"\|1\|GND\|",
            "pin 2 RESET": r"\|2\|RESET",
            "pin 3 VCC": r"\|3\|VCC\|",
            "active-low reset": r"(?i)active[\s-]?low|remains low",
        },
    )


# Was a strict xfail at top_k=6 (lexical gap: 'highest VCC' vs 'ABSOLUTE MAXIMUM RATINGS'); the wider
# top_k=10 window now reaches the ratings table with BM25 alone.
def test_recall_max809_turn1_max_vcc():
    text = _retrieve("datasheet:max809", _turn("bm_max809_pinout_trap", 0))
    assert re.search(r"−0\.3 to 6\.0", text)


def test_recall_max485_turn1_returns_max485_chunks_only():
    # The benchmark turn only requires the datasheet to be loaded; it names no specific fact.
    _retrieve("datasheet:max485", _turn("bm_refuse_unknown", 0))


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Genuine lexical gap: 'never drives the bus / lines sit at idle' shares no terms with the "
        "Driver/Receiver Output Enable (DE/RE) pin descriptions, so BM25 ranks generic application "
        "chunks first. Informational: the turn's expect block does not require this fact."
    ),
)
def test_recall_max485_turn1_enable_pins():
    text = _retrieve("datasheet:max485", _turn("bm_refuse_unknown", 0))
    assert "Driver Output Enable" in text


def test_recall_max485_enable_pins_when_asked_lexically():
    text = _retrieve("datasheet:max485", "Which pins are the driver output enable DE and receiver enable RE?")
    _assert_facts(text, {"DE": r"Driver Output Enable", "RE": r"Receiver Output Enable"})


def test_recall_lm75b_address():
    text = _retrieve(
        "datasheet:lm75b", "What is the 7-bit I2C address of the LM75B and how do A2, A1, A0 configure it?"
    )
    _assert_facts(text, {"fixed MSBs 1001": r"1001", "A2": r"\bA2\b", "A1": r"\bA1\b", "A0": r"\bA0\b"})
