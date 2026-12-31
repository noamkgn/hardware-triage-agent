"""Opt-in live evaluation runner for the v3 multi-turn triage agent.

This file does NOT start with `test_`, so pytest never collects it. A normal run calls the
real OpenAI API and costs credits:

    .venv/Scripts/python.exe -m tests.run_evals_v3
    .venv/Scripts/python.exe -m tests.run_evals_v3 --id mt_carried_followup --id mt_cleared_lookalike

Free, offline mode:

    .venv/Scripts/python.exe -m tests.run_evals_v3 --dry-run

Each case is a short conversation. One catalog, one client and one `OpenAIFileCache` are
shared across the whole suite. A turn that raises (grounding error, API error, ...) is recorded
as an explicit ERROR for its case and the suite continues; model output is never repaired.
Exit codes: 0 = gate passed, 1 = a must_pass case failed/errored, any case errored, the pass
rate is below --min-rate, or the dataset is invalid, 2 = no cases selected.

The deterministic checks are pure functions covered by tests/test_eval_checks_v3.py.
"""

import argparse
import json
import math
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from src.v2.agent import TRIAGE_MODEL
from src.v2.catalog import Catalog, load_catalog
from src.v2.router import ROUTER_MODEL
from src.v3.case_agent import run_turn
from src.v3.case_state import CaseState, TurnRecord, start_case
from tests.run_evals_v2 import (
    _bad_regexes,
    _is_str_list,
    _rate_between_0_and_1,
    check_safety_first_steps,
    check_text,
    compute_gate,
    print_gate,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = PROJECT_ROOT / "data" / "eval_cases_v3.json"
RUNS_DIR = PROJECT_ROOT / "runs"

ALLOWED_EXPECT_KEYS = {
    "outcome_type",
    "datasheet_decision",
    "case_status",
    "required_loaded_docs",
    "forbidden_loaded_docs",
    "forbid_datasheets",
    "required_cited_any",
    "forbidden_cited_doc_ids",
    "required_severities",
    "forbidden_severities",
    "safety_warning",
    "require_safety_first",
    "required_triggered_rules",
    "forbid_triggered_rules",
    "required_sticky_safety",
    "router_must_not_select",
    "text_must_match_all",
    "text_must_match_any",
    "text_must_not_match",
}
_TEXT_KEYS = ("text_must_match_all", "text_must_match_any", "text_must_not_match")
# Keys whose values must be doc_ids that exist in the catalog. `forbidden_*` ids may be fake on purpose.
_CATALOG_ID_KEYS = ("required_loaded_docs", "required_cited_any", "required_sticky_safety", "router_must_not_select")
_TRIAGE_ONLY_KEYS = ("required_severities", "forbidden_severities", "require_safety_first", "required_cited_any")

# ASSUMPTION: standard USD prices per 1M tokens, supplied by the project owner (not read from the API).
# `cache_write_30m` is the input price when a prompt is written to the 30-minute cache.
PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "gpt-6.2-sol": {"input": 2.00, "cache_write_30m": 2.50, "cached_input": 0.10, "output": 10.00},
    "gpt-6-luna": {"input": 0.10, "cache_write_30m": 0.125, "cached_input": 0.01, "output": 0.50},
}
# Conservative: every uncached triage input token is priced as a 30-minute cache write, because
# the triage call always sends a `prompt_cache_key`. Router input is priced at the plain input rate.
PRICING_ASSUMPTION = "triage_uncached_at_cache_write_30m"


# ==============================================================================
# Deterministic checks: (record, state, expect) -> list of failure messages (empty = pass).
# ==============================================================================


def cited_doc_ids(record: TurnRecord) -> set[str]:
    """Every doc_id the model cited in its hypotheses (empty for OUT_OF_SCOPE)."""
    if record.outcome.outcome_type != "TRIAGE":
        return set()
    return {doc_id for h in record.outcome.payload.hypotheses for doc_id in h.source_doc_ids}


def check_turn(record: TurnRecord, state: CaseState, expect: dict[str, Any]) -> list[str]:
    """Run every configured check for one turn. `state` is the state AFTER the turn."""
    failures: list[str] = []
    outcome = record.outcome
    loaded = set(record.loaded_doc_ids)
    cited = cited_doc_ids(record)

    if "outcome_type" in expect and outcome.outcome_type != expect["outcome_type"]:
        failures.append(f"outcome_type: expected {expect['outcome_type']}, got {outcome.outcome_type}")
    if "datasheet_decision" in expect and record.datasheet_decision != expect["datasheet_decision"]:
        failures.append(f"datasheet_decision: expected {expect['datasheet_decision']}, got {record.datasheet_decision}")
    if "case_status" in expect and state.status != expect["case_status"]:
        failures.append(f"case_status: expected {expect['case_status']}, got {state.status}")

    missing = [d for d in expect.get("required_loaded_docs", []) if d not in loaded]
    if missing:
        failures.append(f"required_loaded_docs: not loaded {missing}, loaded {sorted(loaded)}")
    present = [d for d in expect.get("forbidden_loaded_docs", []) if d in loaded]
    if present:
        failures.append(f"forbidden_loaded_docs: loaded {present}")
    if expect.get("forbid_datasheets"):
        datasheets = sorted(d for d in loaded if d.startswith("datasheet:"))
        if datasheets:
            failures.append(f"forbid_datasheets: loaded {datasheets}")

    if "required_cited_any" in expect and not cited & set(expect["required_cited_any"]):
        failures.append(f"required_cited_any: none of {expect['required_cited_any']} cited, cited {sorted(cited)}")
    wrongly_cited = [d for d in expect.get("forbidden_cited_doc_ids", []) if d in cited]
    if wrongly_cited:
        failures.append(f"forbidden_cited_doc_ids: cited {wrongly_cited}")

    if outcome.outcome_type == "TRIAGE":
        payload = outcome.payload
        if "required_severities" in expect and payload.severity not in expect["required_severities"]:
            failures.append(f"required_severities: {payload.severity} not in {expect['required_severities']}")
        if payload.severity in expect.get("forbidden_severities", []):
            failures.append(f"forbidden_severities: severity {payload.severity} is forbidden")
        if expect.get("require_safety_first"):
            failures.extend(check_safety_first_steps(list(payload.diagnostic_steps)))
    else:
        triage_only = [k for k in _TRIAGE_ONLY_KEYS if k in expect]
        if triage_only:
            failures.append(f"{', '.join(triage_only)}: need a TRIAGE outcome, got OUT_OF_SCOPE")

    mode = expect.get("safety_warning")
    warning = outcome.payload.safety_warning
    if mode == "required" and warning is None:
        failures.append("safety_warning: required but missing")
    if mode == "forbidden" and warning is not None:
        failures.append(f"safety_warning: forbidden but present: {warning!r}")

    rules = set(record.triggered_safety_rules)
    missing_rules = sorted(set(expect.get("required_triggered_rules", [])) - rules)
    if missing_rules:
        failures.append(f"required_triggered_rules: missing {missing_rules}, got {sorted(rules)}")
    if expect.get("forbid_triggered_rules") and rules:
        failures.append(f"forbid_triggered_rules: this turn triggered {sorted(rules)}")

    sticky_missing = [d for d in expect.get("required_sticky_safety", []) if d not in state.sticky_safety_doc_ids]
    if sticky_missing:
        failures.append(f"required_sticky_safety: missing {sticky_missing}, got {state.sticky_safety_doc_ids}")
    reselected = [d for d in expect.get("router_must_not_select", []) if d in record.router_selected_doc_ids]
    if reselected:
        failures.append(f"router_must_not_select: Router selected {reselected}")

    # Regex checks over the model's own text (same function as the v2 runner, case-insensitive).
    failures.extend(check_text(record, expect) or [])
    return failures


# ==============================================================================
# Telemetry helpers: cost and latency. Pure functions, None when something is unknown.
# ==============================================================================


def uncached_input_tokens(input_tokens: int | None, cached_tokens: int | None) -> int | None:
    """Input tokens that were not served from the prompt cache (None when input is unknown)."""
    if input_tokens is None:
        return None
    return max(0, input_tokens - (cached_tokens or 0))


def estimate_turn_cost_usd(record: TurnRecord) -> float | None:
    """Estimated cost of one turn (triage + router) in USD, or None.

    None when a model is not in PRICING_USD_PER_1M or any needed token count is missing, so a
    partial sum never understates the cost.
    """
    triage_price = PRICING_USD_PER_1M.get(record.model)
    router_price = PRICING_USD_PER_1M.get(record.router_model)
    uncached = uncached_input_tokens(record.input_tokens, record.cached_tokens)
    if (
        triage_price is None
        or router_price is None
        or uncached is None
        or record.output_tokens is None
        or record.router_input_tokens is None
        or record.router_output_tokens is None
    ):
        return None
    triage = (
        uncached * triage_price["cache_write_30m"]
        + (record.cached_tokens or 0) * triage_price["cached_input"]
        + record.output_tokens * triage_price["output"]
    )
    router = record.router_input_tokens * router_price["input"] + record.router_output_tokens * router_price["output"]
    return (triage + router) / 1_000_000


def sum_known(values: list[Any]) -> Any:
    """Sum of the values that are not None; None when no value is known."""
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def latency_stats(latencies_ms: list[float]) -> dict[str, float | None]:
    """Mean, median and p95 (nearest-rank) of per-turn latencies; all None for an empty list."""
    if not latencies_ms:
        return {"mean_turn_latency_ms": None, "p50_turn_latency_ms": None, "p95_turn_latency_ms": None}
    ordered = sorted(latencies_ms)

    def percentile(p: float) -> float:
        return ordered[max(1, math.ceil(p / 100 * len(ordered))) - 1]

    return {
        "mean_turn_latency_ms": sum(ordered) / len(ordered),
        "p50_turn_latency_ms": percentile(50),
        "p95_turn_latency_ms": percentile(95),
    }


_SUMMED_KEYS = (
    "input_tokens", "cached_tokens", "uncached_input_tokens", "output_tokens", "reasoning_tokens",
    "router_input_tokens", "router_output_tokens", "estimated_cost_usd",
)


def aggregate_turns(turns: list[dict[str, Any]]) -> dict[str, Any]:
    """Telemetry totals (known values only) and latency stats over turn records."""
    totals = {key: sum_known([t[key] for t in turns]) for key in _SUMMED_KEYS}
    return {**totals, **latency_stats([t["total_latency_ms"] for t in turns])}


# ==============================================================================
# Dataset validation
# ==============================================================================


def validate_cases(cases: Any, catalog: Catalog) -> list[str]:
    """Problems that make the dataset unusable (empty list = valid)."""
    if not isinstance(cases, list) or not cases:
        return ["dataset must be a non-empty list"]
    problems: list[str] = []
    seen: set[str] = set()
    for index, case in enumerate(cases):
        cid = case.get("id") if isinstance(case, dict) else None
        where = cid or f"case #{index}"
        if not isinstance(case, dict) or not isinstance(cid, str) or not cid:
            problems.append(f"{where}: needs a string id")
            continue
        if cid in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(cid)
        if not isinstance(case.get("group"), str) or not isinstance(case.get("must_pass"), bool):
            problems.append(f"{where}: needs a string group and a boolean must_pass")
        turns = case.get("turns")
        if not isinstance(turns, list) or not 1 <= len(turns) <= 5:
            problems.append(f"{where}: turns must be a list of 1 to 5 items")
            continue
        for n, turn in enumerate(turns, start=1):
            tag = f"{where} turn {n}"
            if not isinstance(turn, dict) or not str(turn.get("message", "")).strip():
                problems.append(f"{tag}: needs a non-empty message")
                continue
            expect = turn.get("expect")
            if not isinstance(expect, dict) or "outcome_type" not in expect:
                problems.append(f"{tag}: expect must be an object with outcome_type")
                continue
            for key in sorted(set(expect) - ALLOWED_EXPECT_KEYS):
                problems.append(f"{tag}: unknown expect key {key!r}")
            for key in _TEXT_KEYS:
                if key in expect:
                    if not _is_str_list(expect[key]):
                        problems.append(f"{tag}: {key} must be a list of strings")
                    else:
                        problems += [f"{tag}: {key}: invalid regex {bad}" for bad in _bad_regexes(expect[key])]
            for key in _CATALOG_ID_KEYS:
                for doc_id in expect.get(key, []):
                    if catalog.get(doc_id) is None:
                        problems.append(f"{tag}: {key} references {doc_id!r}, which is not in the catalog")
    return problems


def load_cases(path: Path) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def select_cases(cases: list[dict[str, Any]], ids: list[str] | None) -> list[dict[str, Any]]:
    if not ids:
        return cases
    return [c for c in cases if c["id"] in ids]


# ==============================================================================
# Runner
# ==============================================================================


def _turn_record(record: TurnRecord, state: CaseState, expect: dict[str, Any]) -> dict[str, Any]:
    failures = check_turn(record, state, expect)
    return {
        "turn_number": record.turn_number,
        "user_message": record.user_message,
        "status": "FAIL" if failures else "PASS",
        "failures": failures,
        "outcome_type": record.outcome.outcome_type,
        "datasheet_decision": record.datasheet_decision,
        "loaded_doc_ids": list(record.loaded_doc_ids),
        "router_selected_doc_ids": list(record.router_selected_doc_ids),
        "router_mentioned_parts": list(record.router_mentioned_parts),
        "sticky_safety_doc_ids": list(state.sticky_safety_doc_ids),
        "triggered_safety_rules": list(record.triggered_safety_rules),
        "cited_doc_ids": sorted(cited_doc_ids(record)),
        "case_status": state.status,
        "input_tokens": record.input_tokens,
        "output_tokens": record.output_tokens,
        "total_tokens": record.total_tokens,
        "router_total_tokens": record.router_total_tokens,
        "combined_total_tokens": record.combined_total_tokens,
        "cached_tokens": record.cached_tokens,
        "model": record.model,
        "router_model": record.router_model,
        "uncached_input_tokens": uncached_input_tokens(record.input_tokens, record.cached_tokens),
        "reasoning_tokens": record.reasoning_tokens,
        "router_input_tokens": record.router_input_tokens,
        "router_output_tokens": record.router_output_tokens,
        "estimated_cost_usd": estimate_turn_cost_usd(record),
        "triage_latency_ms": record.triage_latency_ms,
        "total_latency_ms": record.total_latency_ms,
        "file_refresh_retried": record.file_refresh_retried,
        "outcome": record.outcome.model_dump(mode="json"),
    }


def run_case(
    case: dict[str, Any],
    catalog: Catalog,
    client: Any,
    file_cache: Any,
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
    state = start_case(case_id=f"eval-{case['id']}")
    error: str | None = None
    for number, turn in enumerate(case["turns"], start=1):
        try:
            result = turn_fn(
                state, turn["message"], catalog, client, file_cache, project_root, **(turn_kwargs or {})
            )
        except Exception as exc:  # per-case isolation; reported explicitly
            error = f"turn {number}: {type(exc).__name__}: {exc}"
            break
        state = result.state
        turns.append(_turn_record(result.record, state, turn["expect"]))

    failures = [f"turn {t['turn_number']}: {m}" for t in turns for m in t["failures"]]
    if error:
        status = "ERROR"
    elif failures:
        status = "FAIL"
    else:
        status = "PASS"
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
        turns=turns,
    )
    return record


def run_suite(
    cases: list[dict[str, Any]],
    catalog: Catalog,
    client: Any,
    file_cache: Any,
    *,
    turn_fn: Callable[..., Any] = run_turn,
    project_root: Path = PROJECT_ROOT,
    turn_kwargs: dict[str, Any] | None = None,
    echo: bool = True,
) -> list[dict[str, Any]]:
    """Run all cases with one shared catalog, client and file cache."""
    records = []
    for i, case in enumerate(cases, start=1):
        rec = run_case(case, catalog, client, file_cache, turn_fn=turn_fn, project_root=project_root, turn_kwargs=turn_kwargs)
        if echo:
            print(f"[{i}/{len(cases)}] {case['id']}: {rec['status']}")
            for t in rec["turns"]:
                print(
                    f"    turn {t['turn_number']}: {t['outcome_type']} {t['datasheet_decision']} "
                    f"loaded={t['loaded_doc_ids']} router={t['router_selected_doc_ids']} "
                    f"parts={t['router_mentioned_parts']} sticky={t['sticky_safety_doc_ids']} "
                    f"tokens={t['combined_total_tokens']} cached={t['cached_tokens']} "
                    f"{t['total_latency_ms']:.0f}ms [{t['status']}]"
                )
        records.append(rec)
    return records


def print_summary(records: list[dict[str, Any]]) -> None:
    print("\n=== Summary ===")
    print(f"{'case':<30} {'result':<6} {'turns':<6} {'tokens':>8} {'cached':>8} {'time':>9}")
    for r in records:
        print(
            f"{r['id']:<30} {r['status']:<6} {r['turns_run']}/{r['turns_expected']:<4} "
            f"{r['total_tokens']:>8} {r['cached_tokens']:>8} {r['total_latency_ms'] / 1000:>8.1f}s"
        )
    print(
        f"{'TOTAL':<30} {'':<6} {'':<6} {sum(r['total_tokens'] for r in records):>8} "
        f"{sum(r['cached_tokens'] for r in records):>8} {sum(r['total_latency_ms'] for r in records) / 1000:>8.1f}s"
    )
    problems = [r for r in records if r["status"] != "PASS"]
    if problems:
        print("\n=== Failures and errors ===")
        for r in problems:
            print(f"[{r['status']}] {r['id']}" + ("" if r["must_pass"] else " (not must-pass)"))
            if r["error"]:
                print(f"    {r['error']}")
            for message in r["failures"]:
                print(f"    - {message}")


def save_report(
    records: list[dict[str, Any]],
    dataset: Path,
    gate: dict[str, Any],
    config: dict[str, Any],
    runs_dir: Path,
    output_path: Path | None = None,
) -> Path:
    """Write the full report and return its path.

    By default it goes to `runs_dir / eval_v3_<timestamp>.json` (git-ignored runs/). With `output_path`
    the report is written exactly there and missing parent folders are created.
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if output_path is not None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        runs_dir.mkdir(parents=True, exist_ok=True)
        path = runs_dir / f"eval_v3_{timestamp}.json"
    all_turns = [t for r in records for t in r["turns"]]
    report = {
        "timestamp": timestamp,
        "dataset": str(dataset),
        "config": config,
        "total": len(records),
        "passed": sum(r["status"] == "PASS" for r in records),
        "failed": sum(r["status"] == "FAIL" for r in records),
        "errors": sum(r["status"] == "ERROR" for r in records),
        "total_tokens": sum(r["total_tokens"] for r in records),
        "cached_tokens": sum(r["cached_tokens"] for r in records),
        "total_latency_ms": sum(r["total_latency_ms"] for r in records),
        **{**aggregate_turns(all_turns), "cached_tokens": sum(r["cached_tokens"] for r in records)},
        "gate": gate,
        "cases": records,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    return path


def git_short_commit(cwd: Path = PROJECT_ROOT) -> str | None:
    """Short HEAD commit hash, or None when git is unavailable or this is not a repository."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=10, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def print_dry_run(selected: list[dict[str, Any]]) -> None:
    print(f"Dry run: {len(selected)} case(s) selected. No API calls are made.\n")
    for case in selected:
        decisions = " ".join(t["expect"].get("datasheet_decision", "-") for t in case["turns"])
        print(f"- {case['id']:<30} {case['group']:<20} turns={len(case['turns'])} decisions={decisions}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run v3 multi-turn evals (live runs spend API credits).")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="Path to the v3 eval JSON.")
    parser.add_argument("--id", action="append", help="Run only this case id (repeatable).")
    parser.add_argument("--min-rate", type=_rate_between_0_and_1, default=None, help="Fail below this pass rate.")
    parser.add_argument("--dry-run", action="store_true", help="Validate and list the cases; no API calls.")
    parser.add_argument("--runs-dir", type=Path, default=RUNS_DIR, help="Where the report is written.")
    parser.add_argument("--output", type=Path, default=None, help="Write the report to exactly this file.")
    parser.add_argument("--reasoning-effort", choices=["low", "medium", "high"], default=None)
    parser.add_argument("--router-reasoning-effort", choices=["none", "low"], default=None)
    return parser.parse_args(argv)


def main(
    argv: list[str] | None = None,
    *,
    client: Any = None,
    file_cache: Any = None,
    catalog: Catalog | None = None,
    turn_fn: Callable[..., Any] = run_turn,
    project_root: Path = PROJECT_ROOT,
) -> int:
    """Entry point. `client`, `file_cache`, `catalog`, `turn_fn` and `project_root` can be injected
    for offline tests; with no injected client a real OpenAI client is built only for a live run."""
    args = parse_args(argv)
    project_root = Path(project_root)
    catalog = catalog if catalog is not None else load_catalog(project_root / "data" / "catalog.json")
    cases = load_cases(args.dataset)
    problems = validate_cases(cases, catalog)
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
    if file_cache is None:
        from src.v2.file_cache import OpenAIFileCache

        file_cache = OpenAIFileCache(repo_root=project_root)

    turn_kwargs: dict[str, Any] = {}
    if args.reasoning_effort:
        turn_kwargs["reasoning_effort"] = args.reasoning_effort
    if args.router_reasoning_effort:
        turn_kwargs["router_reasoning_effort"] = args.router_reasoning_effort

    records = run_suite(selected, catalog, client, file_cache, turn_fn=turn_fn, project_root=project_root, turn_kwargs=turn_kwargs)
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
        "git_commit": git_short_commit(project_root),
    }
    path = save_report(records, args.dataset, gate, config, args.runs_dir, output_path=args.output)
    print(f"\nReport saved to {path}")
    return gate["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
