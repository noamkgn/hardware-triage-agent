"""Opt-in live evaluation runner for the v4 (Hybrid RAG) multi-turn triage agent.

This file does NOT start with `test_`, so pytest never collects it. A normal run calls the
real OpenAI API and costs credits:

    .venv/Scripts/python.exe -m tests.run_evals_v4
    .venv/Scripts/python.exe -m tests.run_evals_v4 --id bm_pca9548a_4turns --bm25-only

Free, offline mode:

    .venv/Scripts/python.exe -m tests.run_evals_v4 --dry-run

It mirrors `tests/run_evals_v3.py` (same dataset format, checks, cost estimate and gate) and
reuses its code. Differences: turns run through `src.v4.case_agent.run_turn` against the v4
catalog overlay, no PDF is ever attached (`record.file_id` is always None; no check here or in v3
depends on it), each case honours its own `max_turns` (default: v3's MAX_TURNS), and every turn
reports its retrieval (`rag=hybrid/10c/1727t/120ms` or `rag=none`) and its vision metadata
(`vision=fast_path/p8` or `vision=none`). `--bm25-only` disables query embeddings for an ablation
run; `--no-vision` turns page images and the inspect_datasheet_pages tool off (text-only v4).
Exit codes are the same as v3.

Vision convention: `run_turn` always returns a `V4VisionMeta` (`reason` says why nothing was shown),
so each turn record has `vision` = its dump, or None only when a custom `turn_fn` returns no vision.
Counters (per case and in the report's top-level `vision` block): `vision_turns_triggered`,
`vision_fast_path_turns`, `vision_tool_pull_turns`, `vision_pages_rendered`.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

from src.v2.agent import TRIAGE_MODEL
from src.v2.catalog import Catalog, load_catalog
from src.v2.router import ROUTER_MODEL
from src.v3.case_state import MAX_TURNS, CaseState, TurnRecord
from src.v4.case_agent import V4RetrievalMeta, build_v4_catalog, run_turn, start_case_v4
from src.v4.ingestion import IngestionManifest, load_manifest
from src.v4.vision import V4VisionMeta
from src.v4.retriever import DEFAULT_MAX_TOKENS, DEFAULT_RRF_K, DEFAULT_TOP_K
from tests.run_evals_v2 import _rate_between_0_and_1, compute_gate, print_gate
from tests.run_evals_v3 import (
    PRICING_ASSUMPTION,
    _turn_record as _v3_turn_record,
    aggregate_turns,
    git_short_commit,
    load_cases,
    print_dry_run,
    print_summary,
    save_report,
    select_cases,
    validate_cases,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = PROJECT_ROOT / "data" / "eval_cases_benchmark.json"
RUNS_DIR = PROJECT_ROOT / "runs"


def retrieval_summary(meta: V4RetrievalMeta | None) -> str:
    """`hybrid/10c/1727t/120ms` (mode/chunks/retrieved tokens/latency) or `none`."""
    if meta is None:
        return "none"
    return (
        f"{meta.mode}/{meta.chunk_count}c/{meta.retrieved_approx_tokens}t/{meta.retrieval_latency_ms:.0f}ms"
    )


def vision_summary(meta: V4VisionMeta | None) -> str:
    """`fast_path/p8`, `tool_pull/p8+p12` or `none`."""
    if meta is None or not meta.triggered:
        return "none"
    return f"{meta.trigger_mode}/" + "+".join(f"p{page}" for page in meta.rendered_pages)


def vision_totals(turns: list[dict[str, Any]]) -> dict[str, int]:
    """Vision counters over per-turn report entries."""
    metas = [t["vision"] for t in turns if t.get("vision")]
    return {
        "vision_turns_triggered": sum(bool(m["triggered"]) for m in metas),
        "vision_fast_path_turns": sum(m["trigger_mode"] == "fast_path" for m in metas),
        "vision_tool_pull_turns": sum(m["trigger_mode"] == "tool_pull" for m in metas),
        "vision_pages_rendered": sum(len(m["rendered_pages"]) for m in metas),
    }


def _turn_record(
    record: TurnRecord,
    state: CaseState,
    expect: dict[str, Any],
    retrieval: V4RetrievalMeta | None,
    vision: V4VisionMeta | None = None,
) -> dict[str, Any]:
    """The v3 per-turn report entry plus the v4 retrieval and vision metadata."""
    entry = _v3_turn_record(record, state, expect)
    entry["file_id"] = record.file_id  # always None in v4; kept so reports stay comparable with v3
    entry["retrieval"] = retrieval.model_dump(mode="json") if retrieval else None
    entry["vision"] = vision.model_dump(mode="json") if vision else None
    return entry


def run_case(
    case: dict[str, Any],
    catalog: Catalog,
    client: Any,
    *,
    turn_fn: Callable[..., Any] = run_turn,
    project_root: Path = PROJECT_ROOT,
    turn_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Play one conversation. An exception ends this case as ERROR (never repaired, never raised)."""
    record: dict[str, Any] = {
        "id": case["id"],
        "group": case["group"],
        "must_pass": case.get("must_pass", True),  # fail-closed
        "description": case.get("description", ""),
    }
    turns: list[dict[str, Any]] = []
    state = start_case_v4(case_id=f"eval-{case['id']}", max_turns=case.get("max_turns", MAX_TURNS))
    error: str | None = None
    for number, turn in enumerate(case["turns"], start=1):
        try:
            result = turn_fn(state, turn["message"], catalog, client, project_root, **(turn_kwargs or {}))
        except Exception as exc:  # per-case isolation; reported explicitly
            error = f"turn {number}: {type(exc).__name__}: {exc}"
            break
        state = result.state
        turns.append(
            _turn_record(result.record, state, turn["expect"], result.retrieval, getattr(result, "vision", None))
        )

    failures = [f"turn {t['turn_number']}: {m}" for t in turns for m in t["failures"]]
    status = "ERROR" if error else "FAIL" if failures else "PASS"
    record.update(
        status=status,
        error=error,
        failures=failures,
        turns_run=len(turns),
        turns_expected=len(case["turns"]),
        final_status=state.status,
        total_tokens=state.total_tokens,
        total_latency_ms=sum(t["total_latency_ms"] for t in turns),
        **{**aggregate_turns(turns), "cached_tokens": sum(t["cached_tokens"] or 0 for t in turns)},
        **vision_totals(turns),
        turns=turns,
    )
    return record


def run_suite(
    cases: list[dict[str, Any]],
    catalog: Catalog,
    client: Any,
    *,
    turn_fn: Callable[..., Any] = run_turn,
    project_root: Path = PROJECT_ROOT,
    turn_kwargs: dict[str, Any] | None = None,
    echo: bool = True,
) -> list[dict[str, Any]]:
    """Run all cases with one shared catalog and client."""
    records = []
    for i, case in enumerate(cases, start=1):
        rec = run_case(case, catalog, client, turn_fn=turn_fn, project_root=project_root, turn_kwargs=turn_kwargs)
        if echo:
            print(f"[{i}/{len(cases)}] {case['id']}: {rec['status']}")
            for t in rec["turns"]:
                meta = V4RetrievalMeta.model_validate(t["retrieval"]) if t["retrieval"] else None
                print(
                    f"    turn {t['turn_number']}: {t['outcome_type']} {t['datasheet_decision']} "
                    f"loaded={t['loaded_doc_ids']} router={t['router_selected_doc_ids']} "
                    f"parts={t['router_mentioned_parts']} sticky={t['sticky_safety_doc_ids']} "
                    f"rag={retrieval_summary(meta)} "
                    f"vision={vision_summary(V4VisionMeta.model_validate(t['vision']) if t['vision'] else None)} "
                    f"tokens={t['combined_total_tokens']} cached={t['cached_tokens']} "
                    f"{t['total_latency_ms']:.0f}ms [{t['status']}]"
                )
        records.append(rec)
    return records


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run v4 Hybrid RAG multi-turn evals (live runs spend API credits).")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="Path to the eval JSON.")
    parser.add_argument("--id", action="append", help="Run only this case id (repeatable).")
    parser.add_argument("--min-rate", type=_rate_between_0_and_1, default=None, help="Fail below this pass rate.")
    parser.add_argument("--dry-run", action="store_true", help="Validate and list the cases; no API calls.")
    parser.add_argument("--runs-dir", type=Path, default=RUNS_DIR, help="Where the report is written.")
    parser.add_argument("--output", type=Path, default=None, help="Write the report to exactly this file.")
    parser.add_argument("--reasoning-effort", choices=["low", "medium", "high"], default=None)
    parser.add_argument("--router-reasoning-effort", choices=["none", "low"], default=None)
    parser.add_argument(
        "--bm25-only", action="store_true", help="Ablation: retrieve with BM25 only (no query embeddings)."
    )
    parser.add_argument(
        "--no-vision", action="store_true", help="Ablation: no page images and no inspect_datasheet_pages tool."
    )
    return parser.parse_args(argv)


def _add_vision_totals(report_path: Path, records: list[dict[str, Any]]) -> None:
    """Add a top-level `vision` block to the report that the frozen v3 `save_report` just wrote."""
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["vision"] = vision_totals([t for r in records for t in r["turns"]])
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


def main(
    argv: list[str] | None = None,
    *,
    client: Any = None,
    catalog: Catalog | None = None,
    manifest: IngestionManifest | None = None,
    turn_fn: Callable[..., Any] = run_turn,
    project_root: Path = PROJECT_ROOT,
) -> int:
    """Entry point. `client`, `catalog`, `manifest`, `turn_fn` and `project_root` can be injected for
    offline tests; with no injected client a real OpenAI client is built only for a live run."""
    args = parse_args(argv)
    project_root = Path(project_root)
    base_catalog = catalog if catalog is not None else load_catalog(project_root / "data" / "catalog.json")
    manifest = manifest if manifest is not None else load_manifest(project_root / "data" / "ingested" / "manifest.json")
    v4_catalog = build_v4_catalog(base_catalog, manifest)  # idempotent: run_turn applies it again
    cases = load_cases(args.dataset)
    problems = validate_cases(cases, v4_catalog)
    if problems:
        print("Invalid eval dataset:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    selected = select_cases(cases, args.id)
    if not selected:
        print("No cases selected (check --id).", file=sys.stderr)
        return 2
    if args.dry_run:
        print_dry_run(selected)
        return 0

    if client is None:
        from src.v3.case_agent import _default_client  # lazy: needs the API key

        client = _default_client()

    turn_kwargs: dict[str, Any] = {}
    if args.reasoning_effort:
        turn_kwargs["reasoning_effort"] = args.reasoning_effort
    if args.router_reasoning_effort:
        turn_kwargs["router_reasoning_effort"] = args.router_reasoning_effort
    run_kwargs = {**turn_kwargs, "manifest": manifest, "use_embeddings": not args.bm25_only,
                  "enable_vision": not args.no_vision}

    records = run_suite(selected, base_catalog, client, turn_fn=turn_fn, project_root=project_root, turn_kwargs=run_kwargs)
    print_summary(records)
    gate = compute_gate(records, args.min_rate)
    print_gate(gate)
    config = {
        **turn_kwargs,
        "dataset_cases": len(cases),
        "ids": args.id,
        "model": TRIAGE_MODEL,
        "router_model": ROUTER_MODEL,
        "pricing_assumption": PRICING_ASSUMPTION,
        "retrieval_mode": "bm25_only" if args.bm25_only else "hybrid",
        "enable_vision": not args.no_vision,
        "top_k": DEFAULT_TOP_K,
        "max_chunk_tokens": DEFAULT_MAX_TOKENS,
        "rrf_k": DEFAULT_RRF_K,
        "git_commit": git_short_commit(project_root),
    }
    output = args.output
    if output is None:
        from datetime import datetime

        output = args.runs_dir / f"eval_v4_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path = save_report(records, args.dataset, gate, config, args.runs_dir, output_path=output)
    _add_vision_totals(path, records)
    print(f"\nReport saved to {path}")
    return gate["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
