"""Opt-in live evaluation runner for the Hardware Triage Agent.

This file does NOT start with `test_`, so pytest never collects it. Running it
calls the real OpenAI API and costs credits:

    .venv/Scripts/python.exe -m tests.run_evals
    .venv/Scripts/python.exe -m tests.run_evals --group safety_critical --limit 2
    .venv/Scripts/python.exe -m tests.run_evals --split all --min-rate 0.9

`--split` defaults to `dev` so the held-out cases are never run by accident
while tuning the prompt. Exit codes: 0 = gate passed, 1 = gate failed (a
must_pass case failed or errored, any case errored, or the overall pass rate is
below --min-rate), 2 = no cases selected.

The deterministic check functions below are pure (no network) and are covered
by tests/test_eval_checks.py. `run_triage` is imported lazily inside main() so
importing this module never needs an API key.
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from src.schemas import TriageResult

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = PROJECT_ROOT / "data" / "eval_cases.json"
RUNS_DIR = PROJECT_ROOT / "runs"

MAX_SECONDARY_CATEGORIES = 2

# --- Keyword heuristics for the safety-first ordering check -----------------
# A "safe" step de-energizes, isolates, or inspects the unit without power.
SAFE_STEP_PATTERNS = [
    r"power[\s-]*off",
    r"power[\s-]*down",
    r"\bshut\s*down\b",
    r"\bdisconnect",
    r"\bunplug",
    r"\bisolat",
    r"de-?energi[sz]e",
    r"remove (?:all )?power",
    r"\bunpowered\b",
    r"\bdischarge",
    r"visual",
    r"continuity",
    r"\bcold (?:check|test|inspection)",
]

# A "live" step measures or tests while the unit is powered or loaded.
LIVE_STEP_PATTERNS = [
    r"power[\s-]*on\b",
    r"power[\s-]*up\b",
    r"\bre-?power",
    r"\benergi[sz]e",
    r"apply (?:power|voltage)",
    r"under (?:load|power)",
    r"while (?:powered|running|operating|charging)",
    r"\blive\b",
    r"\bpowered\b",
    r"oscilloscope|\bscope\b",
    r"measure[^.]*\b(?:voltage|current|rail|ripple)\b",
    r"run (?:the|a) (?:test|load|stress)",
]

# A live keyword inside a negated phrase ("do not power on") is not a live step.
NEGATION_PATTERN = r"\b(?:do not|don't|never|avoid|without)\b"

# Returns True if any regex in `patterns` matches `text` (case-insensitive).
def _matches_any(text: str, patterns: list[str]) -> bool:
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


# Returns True if a step describes live/powered work without a negation phrase
# (e.g., ignores warnings like "do not power on").
def _is_live_step(step: str) -> bool:
    if not _matches_any(step, LIVE_STEP_PATTERNS):
        return False
    return not re.search(NEGATION_PATTERN, step, re.IGNORECASE)


#makes sure that if there is at least one safety step and that it comes before a live step,
#it gets called only when the input requires at least one safety step("require_safety_first", in another file)
# if it return words and not an empty list, than it is a FAIL.
def check_safety_first_ordering(actions: list[str]) -> list[str]:
    """Walk the steps in order: the first isolation step must come before the first live step."""
    for index, step in enumerate(actions, start=1):
        if _matches_any(step, SAFE_STEP_PATTERNS):
            return []
        if _is_live_step(step):
            return [
                f"safety_first_ordering: live/under-load step {index} "
                f"appears before any power-off/isolation/inspection step: {step!r}"
            ]
    return ["safety_first_ordering: no power-off/isolation/inspection step found"]


# --- Deterministic checks- returns an empty list if PASSED, else it is a FAIL ---------------------------------------------------

# Checks that the model's primary category is in the case's `allowed` list.
# Returns [] on pass, or a single-item failure list.
def check_allowed_categories(result: TriageResult, allowed: list[str]) -> list[str]:
    if result.category in allowed:
        return []
    return [f"allowed_categories: category {result.category} not in {allowed}"]


# Ensures every required domain appears in either the primary or secondary categories.
# Returns [] if none are missing, otherwise reports the missing domains.
def check_required_domains(result: TriageResult, required: list[str]) -> list[str]:
    present = {result.category, *result.secondary_categories}
    missing = [d for d in required if d not in present]
    if not missing:
        return []
    return [f"required_domains: missing {missing}, got {sorted(present)}"]


# Checks that the number of secondary categories does not exceed `limit`.
# Returns [] on pass, or a failure message with the actual count.
def check_max_secondary(result: TriageResult, limit: int) -> list[str]:
    count = len(result.secondary_categories)
    if count <= limit:
        return []
    return [f"max_secondary_categories: {count} secondary categories, limit is {limit}"]


# Validates `result.severity` against optional `allowed` and `forbidden` lists.
# Returns all violated severity rules (empty list means pass).
def check_severity(
    result: TriageResult,
    allowed: list[str] | None,
    forbidden: list[str] | None,
) -> list[str]:
    failures = []
    if allowed is not None and result.severity not in allowed:
        failures.append(f"allowed_severities: severity {result.severity} not in {allowed}")
    if forbidden is not None and result.severity in forbidden:
        failures.append(f"forbidden_severities: severity {result.severity} is forbidden")
    return failures


# Checks that `result.confidence` is one of the permitted confidence levels.
# Returns [] on pass, or a failure message otherwise.
def check_confidence(result: TriageResult, allowed: list[str]) -> list[str]:
    if result.confidence in allowed:
        return []
    return [f"allowed_confidences: confidence {result.confidence} not in {allowed}"]


# Enforces presence ("required") or absence ("forbidden") of `result.safety_warning`.
# Returns [] on pass, or a failure message if the rule is violated.
def check_safety_warning(result: TriageResult, mode: str) -> list[str]:
    if mode == "required" and result.safety_warning is None:
        return ["safety_warning: required but missing"]
    if mode == "forbidden" and result.safety_warning is not None:
        return [f"safety_warning: forbidden but present: {result.safety_warning!r}"]
    return []


# Verifies the model flagged at least `minimum` items in `missing_info`.
# Returns [] on pass, or a failure message if too few items were listed.
def check_min_missing_info(result: TriageResult, minimum: int) -> list[str]:
    count = len(result.missing_info)
    if count >= minimum:
        return []
    return [f"min_missing_info: {count} items, need at least {minimum}"]


# Runs the global max-secondary rule plus every check configured in `expect`.
# Collects and returns all failure messages (empty list means the case passed).
def evaluate_case(result: TriageResult, expect: dict[str, Any]) -> list[str]:
    """Run every check named in `expect`; return a list of failure messages (empty = pass)."""
    failures = check_max_secondary(result, MAX_SECONDARY_CATEGORIES)  # global rule, every case

    if "allowed_categories" in expect:
        failures += check_allowed_categories(result, expect["allowed_categories"])
    if "required_domains" in expect:
        failures += check_required_domains(result, expect["required_domains"])
    if "max_secondary_categories" in expect:
        failures += check_max_secondary(result, expect["max_secondary_categories"])
    failures += check_severity(
        result, expect.get("allowed_severities"), expect.get("forbidden_severities")
    )
    if "allowed_confidences" in expect:
        failures += check_confidence(result, expect["allowed_confidences"])
    if "safety_warning" in expect:
        failures += check_safety_warning(result, expect["safety_warning"])
    if "min_missing_info" in expect:
        failures += check_min_missing_info(result, expect["min_missing_info"])
    if expect.get("require_safety_first"):
        failures += check_safety_first_ordering(result.recommended_actions)
    return failures


# --- Runner -----------------------------------------------------------------

# Reads the eval dataset JSON file from disk and returns it as a list of dicts.
def load_cases(path: Path) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# Executes one case via `run_triage`, catching exceptions as ERROR for isolation.
# Evaluates the result, defaults `must_pass` to True (fail-closed), and logs metrics.
def run_case(case: dict[str, Any], run_triage: Callable) -> dict[str, Any]:
    """Run one case. Any exception is recorded as ERROR so the rest of the run continues."""
    record: dict[str, Any] = {
        "id": case["id"],
        "group": case["group"],
        "split": case.get("split"),
        # Fail-closed: a case without an explicit must_pass flag counts toward the gate.
        "must_pass": case.get("must_pass", True),
    }
    try:
        response = run_triage(case["input"])
    except Exception as exc:  # per-case isolation; the error is reported, not hidden
        record.update(status="ERROR", error=f"{type(exc).__name__}: {exc}", failures=[])
        return record

    failures = evaluate_case(response.result, case["expect"])
    record.update(
        status="FAIL" if failures else "PASS",
        failures=failures,
        latency_sec=response.latency_sec,
        prompt_tokens=response.prompt_tokens,
        completion_tokens=response.completion_tokens,
        model=response.model,
        result=response.result.model_dump(),
    )
    return record


# Filters cases strictly in order: by `split`, then by `group`, then truncates to `limit`.
def select_cases(
    cases: list[dict[str, Any]],
    group: str | None,
    limit: int | None,
    split: str = "all",
) -> list[dict[str, Any]]:
    """Filter by split, then group, then apply the limit (in that order)."""
    if split != "all":
        cases = [c for c in cases if c["split"] == split]
    if group is not None:
        cases = [c for c in cases if c["group"] == group]
    if limit is not None:
        cases = cases[:limit]
    return cases


# Prints per-group PASS/FAIL/ERROR counts, details of every failed or errored case,
# and average latency plus total tokens across completed runs.
def print_summary(records: list[dict[str, Any]]) -> None:
    by_group: dict[str, dict[str, int]] = defaultdict(lambda: {"PASS": 0, "FAIL": 0, "ERROR": 0})
    for r in records:
        by_group[r["group"]][r["status"]] += 1

    print("\n=== Summary by group ===")
    for group, counts in by_group.items():
        total = sum(counts.values())
        print(
            f"{group:<18} {counts['PASS']}/{total} passed "
            f"(FAIL={counts['FAIL']}, ERROR={counts['ERROR']})"
        )

    problems = [r for r in records if r["status"] != "PASS"]
    if problems:
        print("\n=== Failures and errors ===")
        for r in problems:
            print(f"[{r['status']}] {r['id']}")
            if r["status"] == "ERROR":
                print(f"    {r['error']}")
            for message in r["failures"]:
                print(f"    - {message}")

    completed = [r for r in records if r["status"] != "ERROR"]
    if completed:
        avg_latency = sum(r["latency_sec"] for r in completed) / len(completed)
        total_tokens = sum(r["prompt_tokens"] + r["completion_tokens"] for r in completed)
        print(f"\nAverage latency: {avg_latency:.2f}s over {len(completed)} completed cases")
        print(f"Total tokens: {total_tokens}")


# Aggregates total, passed, failed, error counts, and pass_rate for a list of records.
# Sets `pass_rate` to None when the list is empty to avoid division by zero.
def _status_counts(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(records)
    passed = sum(r["status"] == "PASS" for r in records)
    return {
        "total": total,
        "passed": passed,
        "failed": sum(r["status"] == "FAIL" for r in records),
        "errors": sum(r["status"] == "ERROR" for r in records),
        "pass_rate": passed / total if total else None,
    }


# Computes gate metrics and process exit code (pure logic, no I/O):
# 2 = no cases run; 1 = must_pass failed, any ERROR, or below min_rate; 0 = passed.
def compute_gate(records: list[dict[str, Any]], min_rate: float | None = None) -> dict[str, Any]:
    """Pure gate logic (no I/O). Returns the summary blocks and the process exit code."""
    must_pass = _status_counts([r for r in records if r["must_pass"]])
    rate_cases = _status_counts([r for r in records if not r["must_pass"]])
    overall = _status_counts(records)

    if must_pass["total"] == 0:
        must_pass_status = "N/A"  # no must-pass case was selected, so there is nothing to gate on
    elif must_pass["passed"] == must_pass["total"]:
        must_pass_status = "PASS"
    else:
        must_pass_status = "FAIL"

    min_rate_met = None
    if min_rate is not None and overall["pass_rate"] is not None:
        min_rate_met = overall["pass_rate"] >= min_rate

    if not records:
        exit_code = 2
    elif must_pass_status == "FAIL" or overall["errors"] > 0 or min_rate_met is False:
        exit_code = 1
    else:
        exit_code = 0

    return {
        "must_pass": {"status": must_pass_status, **must_pass},
        "rate_cases": rate_cases,
        "overall": overall,
        "min_rate": min_rate,
        "min_rate_met": min_rate_met,
        "exit_code": exit_code,
    }


# Formats a `_status_counts` dict as "X/Y passed (Z.Z%)", or "none selected" if empty.
def _format_rate(counts: dict[str, Any]) -> str:
    if counts["total"] == 0:
        return "none selected"
    return f"{counts['passed']}/{counts['total']} passed ({counts['pass_rate']:.1%})"


# Prints the must-pass verdict, non-must-pass and overall pass rates,
# plus whether `--min-rate` was met and a reminder if any ERROR occurred.
def print_gate(gate: dict[str, Any]) -> None:
    must_pass = gate["must_pass"]
    print("\n=== Gate ===")
    print(
        f"Must-pass gate: {must_pass['status']} "
        f"(passed={must_pass['passed']}, failed={must_pass['failed']}, "
        f"errors={must_pass['errors']}, total={must_pass['total']})"
    )
    print(f"Rate cases (non-must-pass): {_format_rate(gate['rate_cases'])}")
    print(f"Overall rate: {_format_rate(gate['overall'])}")
    if gate["min_rate"] is not None:
        verdict = "MET" if gate["min_rate_met"] else "NOT MET"
        print(f"Min rate {gate['min_rate']:.1%}: {verdict}")
    if gate["overall"]["errors"] > 0:
        print("Any ERROR fails the gate.")


# Writes a timestamped JSON report under `runs/` containing summary counts,
# gate results, and full per-case records, then returns the saved file path.
def save_report(
    records: list[dict[str, Any]],
    dataset: Path,
    gate: dict[str, Any],
    split: str,
) -> Path:
    RUNS_DIR.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = RUNS_DIR / f"eval_{timestamp}.json"
    report = {
        "timestamp": timestamp,
        "dataset": str(dataset),
        "split": split,
        "total": len(records),
        "passed": sum(r["status"] == "PASS" for r in records),
        "failed": sum(r["status"] == "FAIL" for r in records),
        "errors": sum(r["status"] == "ERROR" for r in records),
        "gate": gate,
        "cases": records,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    return path


# Argparse validator ensuring `--min-rate` parses as a float within [0.0, 1.0].
def _rate_between_0_and_1(value: str) -> float:
    try:
        rate = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if not 0.0 <= rate <= 1.0:
        raise argparse.ArgumentTypeError(f"{value!r} must be between 0.0 and 1.0")
    return rate


# Defines and parses CLI flags (--dataset, --split, --group, --limit, --min-rate).
# Defaults `--split` to "dev" so held-out cases are not run accidentally.
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run live triage evals (spends API credits).")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="Path to eval JSON.")
    parser.add_argument(
        "--split",
        choices=["dev", "held_out", "all"],
        default="dev",
        help="Which split to run (default: dev, so held_out is never run by accident).",
    )
    parser.add_argument("--group", help="Run only this group, e.g. safety_critical.")
    parser.add_argument("--limit", type=int, help="Run at most N cases (after split/group filters).")
    parser.add_argument(
        "--min-rate",
        type=_rate_between_0_and_1,
        default=None,
        help="Fail (exit 1) if the overall pass rate is below this value (0.0-1.0).",
    )
    return parser.parse_args(argv)

# CLI entry point: filters cases (exits 2 if empty), lazily imports `run_triage`,
# runs all selected cases, prints summary/gate, saves the JSON report, and returns exit code.
def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cases = select_cases(load_cases(args.dataset), args.group, args.limit, args.split)
    if not cases:
        print("No cases selected (check --split / --group / --limit).", file=sys.stderr)
        return 2

    from src.agent import run_triage  # lazy: building the OpenAI client needs the API key

    records = []
    for i, case in enumerate(cases, start=1):
        record = run_case(case, run_triage)
        print(f"[{i}/{len(cases)}] {case['id']}: {record['status']}")
        records.append(record)

    print_summary(records)
    gate = compute_gate(records, args.min_rate)
    print_gate(gate)
    report_path = save_report(records, args.dataset, gate, args.split)
    print(f"\nReport saved to {report_path}")
    return gate["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
