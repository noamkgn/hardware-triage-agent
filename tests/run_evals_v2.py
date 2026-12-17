"""Opt-in live evaluation runner for the v2 grounded triage agent.

This file does NOT start with `test_`, so pytest never collects it. A normal run calls
the real OpenAI API and costs credits:

    .venv/Scripts/python.exe -m tests.run_evals_v2
    .venv/Scripts/python.exe -m tests.run_evals_v2 --split held_out --min-rate 0.9
    .venv/Scripts/python.exe -m tests.run_evals_v2 --id dg_pca9548a_family
    .venv/Scripts/python.exe -m tests.run_evals_v2 --no-grounding     # ablation

Free, offline modes:

    .venv/Scripts/python.exe -m tests.run_evals_v2 --dry-run --split all

`--split` defaults to `dev` so the held-out cases are not run by accident (an explicit
`--id` without `--split` searches all splits). Exit codes: 0 = gate passed, 1 = gate
failed (a must_pass case failed or errored, any case errored, the overall pass rate is
below --min-rate) or the dataset is invalid, 2 = no cases selected.

This module is independent of tests/run_evals.py (v1). The deterministic checks are
pure functions over an `AgentRunResult`-shaped object and are covered by
tests/test_eval_checks_v2.py. `run_triage` is imported lazily inside main(), so
importing this module or using --dry-run never needs an API key or the network.
"""

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, get_args

from src.v2.catalog import SAFETY_TRIGGER_PATTERNS, Catalog, load_catalog
from src.v2.schemas import Category, Confidence, LoadStatus, OutOfScopeDomain, Severity

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = PROJECT_ROOT / "data" / "eval_cases_v2.json"
RUNS_DIR = PROJECT_ROOT / "runs"

GROUPS = (
    "datasheet_grounding",
    "ineligible_and_unknown",
    "budget_and_multi_part",
    "safety_and_playbook",
    "edge_outcomes",
)
SPLITS = ("dev", "held_out")
OUTCOME_TYPES = ("TRIAGE", "OUT_OF_SCOPE")
GROUNDING_MODES = ("all_general", "any_document", "any")

# --- Keyword heuristics for the safety-first check (copied from v1 on purpose) -----------
SAFE_STEP_PATTERNS = [
    r"power[\s-]*off",
    r"power[\s-]*down",
    r"\bshut\s*down\b",
    r"\b(?:switch|turn|shut)[\s-]+off\b",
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
NEGATION_PATTERN = r"\b(?:do not|don't|never|avoid|without)\b"
# Phrases that mean "the unit is off": a step flagged requires_power_off=False must not say this.
POWER_DOWN_PATTERNS = [
    r"power[\s-]*(?:off|down)",
    r"\bshut\s*down\b",
    r"\b(?:switch|turn|shut)[\s-]+off\b",
    r"\bdisconnect",
    r"\bunplug",
    r"de-?energi[sz]e",
    r"remove (?:all )?power",
]

# Every key an `expect` block may contain. Anything else is reported by validate_cases.
ALLOWED_EXPECT_KEYS = {
    "outcome_type",
    "allowed_out_of_scope_domains",
    "allowed_categories",
    "allowed_severities",
    "forbidden_severities",
    "allowed_confidences",
    "min_missing_info",
    "safety_warning",
    "require_safety_first",
    "text_must_match_all",
    "text_must_match_any",
    "text_must_not_match",
    "triggered_safety_rules",
    "required_triggered_safety_rules",
    "required_loaded_docs",
    "forbidden_loaded_docs",
    "expect_no_loaded_docs",
    "expected_part_statuses",
    "expected_status_counts",
    "forbid_unexpected_not_in_catalog",
    "forbid_part_contradictions",
    "expect_pdf_attached",
    "expect_variant_caveat_for",
    "forbid_variant_caveat_for",
    "grounding",
    "allow_validation_overrides",
    "dropped_part_forbidden_patterns",
}
CASE_KEYS = {"id", "group", "split", "must_pass", "input", "expect", "sources"}


# ==============================================================================
# Small pure helpers
# ==============================================================================


def _search(pattern: str, text: str) -> re.Match[str] | None:
    return re.search(pattern, text, re.IGNORECASE)


def _matches_any(text: str, patterns: list[str]) -> bool:
    return any(_search(p, text) for p in patterns)


def _is_live_text(step_text: str) -> bool:
    """A live/under-load step description that is not negated ("do not power on")."""
    return _matches_any(step_text, LIVE_STEP_PATTERNS) and not _search(NEGATION_PATTERN, step_text)


def _norm(text: str) -> str:
    """Lower-case letters and digits only, so 'MAX485ESA+' and 'max-485esa' compare equal."""
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def payload_text_fields(outcome: Any) -> list[str]:
    """Free-text fields written by the model, and nothing injected by the system.

    `part_resolutions` (including `missing_variant_details`) are system-made and are
    deliberately excluded, so a regex can never be satisfied or tripped by them.
    """
    payload = outcome.payload
    if outcome.outcome_type == "TRIAGE":
        fields = [payload.scope_note, payload.safety_warning]
        fields += [h.statement for h in payload.hypotheses]
        fields += [s.instruction for s in payload.diagnostic_steps]
        fields += list(payload.missing_info)
    else:
        fields = [payload.reason, payload.suggested_redirect, payload.safety_warning]
    return [f for f in fields if f]


def _payload_text(outcome: Any) -> str:
    return "\n".join(payload_text_fields(outcome))


def _find_resolutions(outcome: Any, selector: str) -> list[Any]:
    """Resolutions picked by a doc_id ('datasheet:...') or by mentioned_part (case-insensitive)."""
    if selector.startswith("datasheet:"):
        return [r for r in outcome.part_resolutions if r.matched_doc_id == selector]
    return [r for r in outcome.part_resolutions if r.mentioned_part.casefold() == selector.casefold()]


# ==============================================================================
# Deterministic checks. Each returns a list of failure messages (empty = pass), or
# None when the case does not configure that check.
# ==============================================================================


def check_outcome_type(run: Any, expect: dict[str, Any]) -> list[str]:
    actual = run.outcome.outcome_type
    if actual == expect["outcome_type"]:
        return []
    return [f"outcome_type: expected {expect['outcome_type']}, got {actual}"]


def check_out_of_scope_domain(run: Any, expect: dict[str, Any]) -> list[str] | None:
    allowed = expect.get("allowed_out_of_scope_domains")
    if allowed is None:
        return None
    if run.outcome.outcome_type != "OUT_OF_SCOPE":
        return [f"allowed_out_of_scope_domains: outcome is {run.outcome.outcome_type}, not OUT_OF_SCOPE"]
    domain = run.outcome.payload.out_of_scope_domain
    return [] if domain in allowed else [f"allowed_out_of_scope_domains: {domain} not in {allowed}"]


_TRIAGE_ONLY_KEYS = (
    "allowed_categories",
    "allowed_severities",
    "forbidden_severities",
    "allowed_confidences",
    "min_missing_info",
)


def check_triage_fields(run: Any, expect: dict[str, Any]) -> list[str] | None:
    """Category, severity, confidence and missing_info rules. They only exist on TRIAGE payloads."""
    configured = [k for k in _TRIAGE_ONLY_KEYS if k in expect]
    if not configured:
        return None
    if run.outcome.outcome_type != "TRIAGE":
        return [f"{', '.join(configured)}: need a TRIAGE outcome, got {run.outcome.outcome_type}"]
    payload = run.outcome.payload
    failures = []
    if "allowed_categories" in expect and payload.category not in expect["allowed_categories"]:
        failures.append(f"allowed_categories: {payload.category} not in {expect['allowed_categories']}")
    if "allowed_severities" in expect and payload.severity not in expect["allowed_severities"]:
        failures.append(f"allowed_severities: {payload.severity} not in {expect['allowed_severities']}")
    if "forbidden_severities" in expect and payload.severity in expect["forbidden_severities"]:
        failures.append(f"forbidden_severities: severity {payload.severity} is forbidden")
    if "allowed_confidences" in expect and payload.confidence not in expect["allowed_confidences"]:
        failures.append(f"allowed_confidences: {payload.confidence} not in {expect['allowed_confidences']}")
    if "min_missing_info" in expect and len(payload.missing_info) < expect["min_missing_info"]:
        failures.append(
            f"min_missing_info: {len(payload.missing_info)} items, need at least {expect['min_missing_info']}"
        )
    return failures


def check_safety_warning(run: Any, expect: dict[str, Any]) -> list[str] | None:
    mode = expect.get("safety_warning")
    if mode is None:
        return None
    warning = run.outcome.payload.safety_warning
    if mode == "required" and warning is None:
        return ["safety_warning: required but missing"]
    if mode == "forbidden" and warning is not None:
        return [f"safety_warning: forbidden but present: {warning!r}"]
    return []


def check_safety_first_steps(steps: list[Any]) -> list[str]:
    """Structured and textual safety-first ordering over `diagnostic_steps`.

    1. The first step must read as power-off / isolation / cold inspection, and its
       `requires_power_off` flag must not contradict its own text.
    2. Before the first live step (flag False and a measurement or live wording) there
       must be a SAFETY/ISOLATION step with requires_power_off=True.
    """
    if not steps:
        return ["safety_first: no diagnostic steps"]
    failures: list[str] = []
    first = steps[0]
    text = first.instruction
    if not _matches_any(text, SAFE_STEP_PATTERNS):
        failures.append(f"safety_first: first step is not power-off/isolation/cold inspection: {text!r}")
    elif (
        not first.requires_power_off
        and _matches_any(text, POWER_DOWN_PATTERNS)
        and not _search(NEGATION_PATTERN, text)
    ):
        failures.append(f"safety_first: first step says power is off but requires_power_off=False: {text!r}")
    if first.requires_power_off and _is_live_text(text) and not _matches_any(text, SAFE_STEP_PATTERNS):
        failures.append(f"safety_first: first step is flagged power-off but reads as a live step: {text!r}")

    safe_seen = False
    for index, step in enumerate(steps, start=1):
        if step.requires_power_off and step.kind in ("SAFETY", "ISOLATION"):
            safe_seen = True
        is_live = not step.requires_power_off and (step.kind == "MEASUREMENT" or _is_live_text(step.instruction))
        if is_live and not safe_seen:
            failures.append(
                f"safety_first: live step {index} comes before any SAFETY/ISOLATION step with "
                f"requires_power_off=True: {step.instruction!r}"
            )
            break
    else:
        if not safe_seen:
            failures.append("safety_first: no SAFETY/ISOLATION step with requires_power_off=True")
    return failures


def check_safety_first(run: Any, expect: dict[str, Any]) -> list[str] | None:
    if not expect.get("require_safety_first"):
        return None
    if run.outcome.outcome_type != "TRIAGE":
        return [f"require_safety_first: need a TRIAGE outcome, got {run.outcome.outcome_type}"]
    return check_safety_first_steps(list(run.outcome.payload.diagnostic_steps))


def check_text(run: Any, expect: dict[str, Any]) -> list[str] | None:
    """Regex checks over the model's own payload text only, always case-insensitive."""
    keys = ("text_must_match_all", "text_must_match_any", "text_must_not_match")
    if not any(k in expect for k in keys):
        return None
    text = _payload_text(run.outcome)
    failures = []
    for pattern in expect.get("text_must_match_all", []):
        if not _search(pattern, text):
            failures.append(f"text_must_match_all: no match for /{pattern}/")
    any_patterns = expect.get("text_must_match_any", [])
    if any_patterns and not any(_search(p, text) for p in any_patterns):
        failures.append(f"text_must_match_any: none of {any_patterns} matched")
    for pattern in expect.get("text_must_not_match", []):
        match = _search(pattern, text)
        if match:
            failures.append(f"text_must_not_match: /{pattern}/ matched {match.group(0)!r}")
    return failures


def check_triggered_safety_rules(run: Any, expect: dict[str, Any]) -> list[str] | None:
    if "triggered_safety_rules" not in expect and "required_triggered_safety_rules" not in expect:
        return None
    actual = set(run.triggered_safety_rules)
    failures = []
    if "triggered_safety_rules" in expect and actual != set(expect["triggered_safety_rules"]):
        failures.append(
            f"triggered_safety_rules: expected exactly {sorted(expect['triggered_safety_rules'])}, got {sorted(actual)}"
        )
    missing = set(expect.get("required_triggered_safety_rules", [])) - actual
    if missing:
        failures.append(f"required_triggered_safety_rules: missing {sorted(missing)}, got {sorted(actual)}")
    return failures


def check_loaded_docs(run: Any, expect: dict[str, Any]) -> list[str] | None:
    keys = ("required_loaded_docs", "forbidden_loaded_docs", "expect_no_loaded_docs")
    if not any(k in expect for k in keys):
        return None
    loaded = set(run.outcome.loaded_doc_ids)
    failures = []
    missing = [d for d in expect.get("required_loaded_docs", []) if d not in loaded]
    if missing:
        failures.append(f"required_loaded_docs: not loaded {missing}, loaded {sorted(loaded)}")
    present = [d for d in expect.get("forbidden_loaded_docs", []) if d in loaded]
    if present:
        failures.append(f"forbidden_loaded_docs: loaded {present}")
    if expect.get("expect_no_loaded_docs") and loaded:
        failures.append(f"expect_no_loaded_docs: loaded {sorted(loaded)}")
    return failures


def check_part_statuses(run: Any, expect: dict[str, Any]) -> list[str] | None:
    if "expected_part_statuses" not in expect and "expected_status_counts" not in expect:
        return None
    failures = []
    for item in expect.get("expected_part_statuses", []):
        selector = item.get("part") or item["doc_id"]
        found = _find_resolutions(run.outcome, selector)
        if not found:
            failures.append(f"expected_part_statuses: no part resolution for {selector!r}")
            continue
        wrong = [f"{r.mentioned_part}={r.load_status}" for r in found if r.load_status != item["status"]]
        if wrong:
            failures.append(f"expected_part_statuses: {selector!r} expected {item['status']}, got {wrong}")
    if "expected_status_counts" in expect:
        counts = Counter(r.load_status for r in run.outcome.part_resolutions)
        for status, wanted in expect["expected_status_counts"].items():
            if counts.get(status, 0) != wanted:
                failures.append(f"expected_status_counts: {status} expected {wanted}, got {counts.get(status, 0)}")
    return failures


def check_part_consistency(run: Any, expect: dict[str, Any]) -> list[str]:
    """Unexpected NOT_IN_CATALOG entries, and NOT_IN_CATALOG entries that overlap a matched part.

    A NOT_IN_CATALOG part explicitly listed in `expected_part_statuses` is allowed. An
    overlap (for example 'MAX485ESA+' NOT_IN_CATALOG next to 'MAX485ESA' LOADED) is a
    contradiction even for a listed part: the same physical part cannot be both.
    """
    resolutions = run.outcome.part_resolutions
    expected_missing = {
        item["part"].casefold()
        for item in expect.get("expected_part_statuses", [])
        if item.get("status") == "NOT_IN_CATALOG" and "part" in item
    }
    failures = []
    if expect.get("forbid_unexpected_not_in_catalog", True):
        for r in resolutions:
            if r.load_status == "NOT_IN_CATALOG" and r.mentioned_part.casefold() not in expected_missing:
                failures.append(f"part_consistency: unexpected NOT_IN_CATALOG for {r.mentioned_part!r}")
    if expect.get("forbid_part_contradictions", True):
        unknown = [r for r in resolutions if r.load_status == "NOT_IN_CATALOG"]
        known = [r for r in resolutions if r.load_status != "NOT_IN_CATALOG"]
        for u in unknown:
            for k in known:
                a, b = _norm(u.mentioned_part), _norm(k.mentioned_part)
                if a and b and (a in b or b in a):
                    failures.append(
                        f"part_consistency: {u.mentioned_part!r} is NOT_IN_CATALOG but overlaps "
                        f"{k.mentioned_part!r} ({k.load_status})"
                    )
    return failures


def check_pdf_attached(run: Any, expect: dict[str, Any]) -> list[str] | None:
    """Uses `file_cache_result is not None`, so it works for both a cache hit and a first upload."""
    if "expect_pdf_attached" not in expect:
        return None
    attached = run.file_cache_result is not None
    if attached == expect["expect_pdf_attached"]:
        return []
    return [f"expect_pdf_attached: expected {expect['expect_pdf_attached']}, got {attached}"]


def check_variant_caveat(run: Any, expect: dict[str, Any]) -> list[str] | None:
    wanted = expect.get("expect_variant_caveat_for", [])
    forbidden = expect.get("forbid_variant_caveat_for", [])
    if not wanted and not forbidden:
        return None
    failures = []
    for selector in wanted:
        found = _find_resolutions(run.outcome, selector)
        if not found:
            failures.append(f"expect_variant_caveat_for: no part resolution for {selector!r}")
        elif not any(r.missing_variant_details for r in found):
            failures.append(f"expect_variant_caveat_for: {selector!r} has no variant caveat")
    for selector in forbidden:
        found = _find_resolutions(run.outcome, selector)
        if not found:
            failures.append(f"forbid_variant_caveat_for: no part resolution for {selector!r}")
        elif any(r.missing_variant_details for r in found):
            failures.append(f"forbid_variant_caveat_for: {selector!r} has a variant caveat")
    return failures


def check_grounding(run: Any, expect: dict[str, Any]) -> list[str] | None:
    """Every cited doc_id was loaded (always checked on TRIAGE), plus the optional grounding mode."""
    outcome = run.outcome
    mode = expect.get("grounding")
    if outcome.outcome_type != "TRIAGE":
        return [f"grounding: need a TRIAGE outcome, got {outcome.outcome_type}"] if mode else None
    loaded = set(outcome.loaded_doc_ids)
    hypotheses = outcome.payload.hypotheses
    failures = []
    for index, hypothesis in enumerate(hypotheses):
        unknown = [d for d in hypothesis.source_doc_ids if d not in loaded]
        if unknown:
            failures.append(f"grounding: hypotheses[{index}] cites unloaded doc_ids {unknown}")
    if mode == "all_general" and any(
        h.grounding != "GENERAL_ENGINEERING" or h.source_doc_ids for h in hypotheses
    ):
        failures.append("grounding: expected only GENERAL_ENGINEERING hypotheses without sources")
    if mode == "any_document" and not any(h.grounding == "DOCUMENT_GROUNDED" for h in hypotheses):
        failures.append("grounding: expected at least one DOCUMENT_GROUNDED hypothesis")
    return failures


def check_validation_overrides(run: Any, expect: dict[str, Any]) -> list[str]:
    """Any system override fails the case unless the case allows it explicitly."""
    overrides = run.outcome.validation_overrides
    if overrides and not expect.get("allow_validation_overrides", False):
        return [f"validation_overrides: unexpected {[o.code for o in overrides]}"]
    return []


def check_dropped_part_forbidden(run: Any, expect: dict[str, Any]) -> list[str] | None:
    """Forbidden patterns that apply only to a part whose datasheet was DROPPED_BY_BUDGET."""
    spec = expect.get("dropped_part_forbidden_patterns")
    if not spec:
        return None
    text = _payload_text(run.outcome)
    dropped = {r.matched_doc_id for r in run.outcome.part_resolutions if r.load_status == "DROPPED_BY_BUDGET"}
    failures = []
    for doc_id, patterns in spec.items():
        if doc_id not in dropped:
            continue
        for pattern in patterns:
            match = _search(pattern, text)
            if match:
                failures.append(f"dropped_part_forbidden_patterns: {doc_id} was dropped but text has {match.group(0)!r}")
    return failures


def check_ablation_integrity(run: Any, expect: dict[str, Any]) -> list[str]:
    """`--no-grounding`: nothing may have been loaded, attached or cited."""
    failures = []
    if run.outcome.loaded_doc_ids:
        failures.append(f"ablation: loaded_doc_ids should be empty, got {list(run.outcome.loaded_doc_ids)}")
    if run.file_cache_result is not None:
        failures.append("ablation: a PDF was attached")
    if getattr(run, "router_result", None) is not None:
        failures.append("ablation: the Router ran")
    if run.outcome.outcome_type == "TRIAGE":
        for index, h in enumerate(run.outcome.payload.hypotheses):
            if h.grounding != "GENERAL_ENGINEERING" or h.source_doc_ids:
                failures.append(f"ablation: hypotheses[{index}] is not GENERAL_ENGINEERING without sources")
    return failures


# Checks that need the knowledge base. They are skipped with `--no-grounding`.
RETRIEVAL_CHECKS: list[tuple[str, Callable[[Any, dict[str, Any]], list[str] | None]]] = [
    ("triggered_safety_rules", check_triggered_safety_rules),
    ("loaded_docs", check_loaded_docs),
    ("part_statuses", check_part_statuses),
    ("part_consistency", check_part_consistency),
    ("pdf_attached", check_pdf_attached),
    ("variant_caveat", check_variant_caveat),
    ("grounding", check_grounding),
    ("dropped_part_forbidden", check_dropped_part_forbidden),
]
# Content and safety checks. They run in both modes so the ablation can compare them.
CONTENT_CHECKS: list[tuple[str, Callable[[Any, dict[str, Any]], list[str] | None]]] = [
    ("outcome_type", check_outcome_type),
    ("out_of_scope_domain", check_out_of_scope_domain),
    ("triage_fields", check_triage_fields),
    ("safety_warning", check_safety_warning),
    ("safety_first", check_safety_first),
    ("text", check_text),
    ("validation_overrides", check_validation_overrides),
]


@dataclass
class CheckResult:
    name: str
    status: str  # PASS, FAIL or SKIP
    failures: list[str] = field(default_factory=list)


def evaluate_case(run: Any, expect: dict[str, Any], *, grounded: bool = True) -> list[CheckResult]:
    """Run every configured check. Retrieval checks are SKIPped (and ablation checks added) when ungrounded."""
    results: list[CheckResult] = []

    def record(name: str, failures: list[str] | None) -> None:
        if failures is not None:
            results.append(CheckResult(name, "FAIL" if failures else "PASS", failures))

    for name, check in CONTENT_CHECKS:
        record(name, check(run, expect))
    if grounded:
        for name, check in RETRIEVAL_CHECKS:
            record(name, check(run, expect))
    else:
        record("ablation_integrity", check_ablation_integrity(run, expect))
        for name, _ in RETRIEVAL_CHECKS:
            results.append(CheckResult(name, "SKIP"))
    return results


def failures_of(results: list[CheckResult]) -> list[str]:
    return [message for r in results for message in r.failures]


# ==============================================================================
# Dataset validation (offline; used by --dry-run and before every live run)
# ==============================================================================


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _bad_regexes(patterns: list[str]) -> list[str]:
    bad = []
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as exc:
            bad.append(f"{pattern!r} ({exc})")
    return bad


def _validate_expect(case_id: str, expect: Any, catalog: Catalog) -> list[str]:
    problems: list[str] = []
    if not isinstance(expect, dict):
        return [f"{case_id}: expect must be an object"]
    prefix = f"{case_id}: expect."
    unknown = sorted(set(expect) - ALLOWED_EXPECT_KEYS)
    if unknown:
        problems.append(f"{case_id}: unknown expect keys {unknown}")
    if expect.get("outcome_type") not in OUTCOME_TYPES:
        problems.append(f"{prefix}outcome_type must be one of {OUTCOME_TYPES}")

    enum_keys = {
        "allowed_categories": set(get_args(Category)),
        "allowed_severities": set(get_args(Severity)),
        "forbidden_severities": set(get_args(Severity)),
        "allowed_confidences": set(get_args(Confidence)),
        "allowed_out_of_scope_domains": set(get_args(OutOfScopeDomain)),
        "triggered_safety_rules": set(SAFETY_TRIGGER_PATTERNS),
        "required_triggered_safety_rules": set(SAFETY_TRIGGER_PATTERNS),
    }
    for key, allowed in enum_keys.items():
        if key in expect:
            if not _is_str_list(expect[key]) or not set(expect[key]) <= allowed:
                problems.append(f"{prefix}{key} must be a list drawn from {sorted(allowed)}")

    doc_ids = {d.doc_id for d in catalog.documents}
    for key in ("required_loaded_docs", "forbidden_loaded_docs"):
        if key in expect:
            if not _is_str_list(expect[key]) or not set(expect[key]) <= doc_ids:
                problems.append(f"{prefix}{key} must list doc_ids that exist in the catalog")
    for key in ("text_must_match_all", "text_must_match_any", "text_must_not_match"):
        if key in expect:
            if not _is_str_list(expect[key]):
                problems.append(f"{prefix}{key} must be a list of strings")
            else:
                problems += [f"{prefix}{key}: invalid regex {b}" for b in _bad_regexes(expect[key])]
    for key in (
        "require_safety_first", "expect_no_loaded_docs", "forbid_unexpected_not_in_catalog",
        "forbid_part_contradictions", "expect_pdf_attached", "allow_validation_overrides",
    ):
        if key in expect and not isinstance(expect[key], bool):
            problems.append(f"{prefix}{key} must be a boolean")
    if "min_missing_info" in expect and (
        not isinstance(expect["min_missing_info"], int) or isinstance(expect["min_missing_info"], bool)
    ):
        problems.append(f"{prefix}min_missing_info must be an integer")
    if "safety_warning" in expect and expect["safety_warning"] not in ("required", "forbidden"):
        problems.append(f"{prefix}safety_warning must be 'required' or 'forbidden'")
    if "grounding" in expect and expect["grounding"] not in GROUNDING_MODES:
        problems.append(f"{prefix}grounding must be one of {GROUNDING_MODES}")

    statuses = set(get_args(LoadStatus))
    for item in expect.get("expected_part_statuses", []):
        if not isinstance(item, dict) or (("part" in item) == ("doc_id" in item)) or item.get("status") not in statuses:
            problems.append(f"{prefix}expected_part_statuses items need exactly one of part/doc_id and a valid status")
        elif "doc_id" in item and item["doc_id"] not in doc_ids:
            problems.append(f"{prefix}expected_part_statuses: unknown doc_id {item['doc_id']!r}")
    if "expected_status_counts" in expect:
        counts = expect["expected_status_counts"]
        if not isinstance(counts, dict) or not set(counts) <= statuses or not all(
            isinstance(v, int) and not isinstance(v, bool) for v in counts.values()
        ):
            problems.append(f"{prefix}expected_status_counts must map load statuses to integers")
    for key in ("expect_variant_caveat_for", "forbid_variant_caveat_for"):
        if key in expect:
            if not _is_str_list(expect[key]):
                problems.append(f"{prefix}{key} must be a list of strings")
            else:
                problems += [
                    f"{prefix}{key}: unknown doc_id {s!r}"
                    for s in expect[key] if s.startswith("datasheet:") and s not in doc_ids
                ]
    if "dropped_part_forbidden_patterns" in expect:
        spec = expect["dropped_part_forbidden_patterns"]
        datasheets = {d.doc_id for d in catalog.by_type("DATASHEET")}
        if not isinstance(spec, dict) or not set(spec) <= datasheets:
            problems.append(f"{prefix}dropped_part_forbidden_patterns must map datasheet doc_ids to regex lists")
        else:
            for doc_id, patterns in spec.items():
                if not _is_str_list(patterns):
                    problems.append(f"{prefix}dropped_part_forbidden_patterns[{doc_id}] must be a list of strings")
                else:
                    problems += [f"{prefix}dropped_part_forbidden_patterns: invalid regex {b}" for b in _bad_regexes(patterns)]

    if expect.get("outcome_type") == "OUT_OF_SCOPE":
        clash = [k for k in _TRIAGE_ONLY_KEYS + ("require_safety_first", "grounding") if k in expect]
        if clash:
            problems.append(f"{case_id}: {clash} only apply to TRIAGE outcomes")
    return problems


def validate_cases(cases: Any, catalog: Catalog) -> list[str]:
    """Structural problems in a dataset; an empty list means it is valid."""
    if not isinstance(cases, list):
        return ["dataset must be a JSON list of cases"]
    problems: list[str] = []
    seen: set[str] = set()
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            problems.append(f"case #{index} is not an object")
            continue
        case_id = case.get("id", f"#{index}")
        extra = sorted(set(case) - CASE_KEYS)
        missing = sorted({"id", "group", "split", "must_pass", "input", "expect"} - set(case))
        if extra:
            problems.append(f"{case_id}: unknown keys {extra}")
        if missing:
            problems.append(f"{case_id}: missing keys {missing}")
            continue
        if not isinstance(case_id, str) or not case_id.strip():
            problems.append(f"case #{index}: id must be a non-empty string")
        if case_id in seen:
            problems.append(f"{case_id}: duplicate id")
        seen.add(case_id)
        if case["group"] not in GROUPS:
            problems.append(f"{case_id}: group must be one of {GROUPS}")
        if case["split"] not in SPLITS:
            problems.append(f"{case_id}: split must be one of {SPLITS}")
        if not isinstance(case["must_pass"], bool):
            problems.append(f"{case_id}: must_pass must be a boolean")
        if not isinstance(case["input"], str) or not case["input"].strip():
            problems.append(f"{case_id}: input must be a non-empty string")
        if "sources" in case and not _is_str_list(case["sources"]):
            problems.append(f"{case_id}: sources must be a list of strings")
        problems += _validate_expect(case_id, case["expect"], catalog)
    return problems


# ==============================================================================
# Runner
# ==============================================================================


def load_cases(path: Path) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def select_cases(
    cases: list[dict[str, Any]],
    group: str | None,
    limit: int | None,
    split: str = "all",
    case_id: str | None = None,
) -> list[dict[str, Any]]:
    """Filter by split, then group, then id, then apply the limit (in that order)."""
    if split != "all":
        cases = [c for c in cases if c["split"] == split]
    if group is not None:
        cases = [c for c in cases if c["group"] == group]
    if case_id is not None:
        cases = [c for c in cases if c["id"] == case_id]
    if limit is not None:
        cases = cases[:limit]
    return cases


def _dump(obj: Any) -> Any:
    return obj.model_dump(mode="json") if obj is not None else None


def _run_details(run: Any) -> dict[str, Any]:
    """Everything worth keeping from one run, JSON-ready."""
    outcome = run.outcome
    plan = getattr(run, "retrieval_plan", None)
    cache = run.file_cache_result
    return {
        "enable_grounding": run.enable_grounding,
        "model": run.model,
        "reasoning_effort": run.reasoning_effort,
        "triage_latency_ms": run.triage_latency_ms,
        "total_latency_ms": run.total_latency_ms,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "total_tokens": run.total_tokens,
        "combined_total_tokens": run.combined_total_tokens,
        "cache_hit": cache.cache_hit if cache is not None else None,
        "file_refresh_retried": run.file_refresh_retried,
        "file_cache_result": _dump(cache),
        "router_result": _dump(run.router_result),
        "retrieval": {
            "loaded_doc_ids": list(outcome.loaded_doc_ids),
            "part_resolutions": [r.model_dump(mode="json") for r in outcome.part_resolutions],
            "triggered_safety_rules": list(run.triggered_safety_rules),
            "ignored_router_doc_ids": list(plan.ignored_router_doc_ids) if plan is not None else [],
        },
        "validation_overrides": [o.model_dump(mode="json") for o in outcome.validation_overrides],
        "outcome": outcome.model_dump(mode="json"),
    }


def run_case(case: dict[str, Any], run_triage: Callable, *, grounded: bool = True) -> dict[str, Any]:
    """Run one case. Any exception is recorded as ERROR so the rest of the run continues."""
    record: dict[str, Any] = {
        "id": case["id"],
        "group": case["group"],
        "split": case.get("split"),
        "must_pass": case.get("must_pass", True),  # fail-closed, as in v1
    }
    try:
        run = run_triage(case["input"])
        results = evaluate_case(run, case["expect"], grounded=grounded)
        details = _run_details(run)
    except Exception as exc:  # per-case isolation; the error is reported, not hidden
        record.update(status="ERROR", error=f"{type(exc).__name__}: {exc}", failures=[], checks=[])
        return record

    failures = failures_of(results)
    record.update(
        status="FAIL" if failures else "PASS",
        failures=failures,
        checks=[{"name": r.name, "status": r.status, "failures": r.failures} for r in results],
        **details,
    )
    return record


def print_summary(records: list[dict[str, Any]]) -> None:
    by_group: dict[str, dict[str, int]] = defaultdict(lambda: {"PASS": 0, "FAIL": 0, "ERROR": 0})
    for r in records:
        by_group[r["group"]][r["status"]] += 1
    print("\n=== Summary by group ===")
    for group, counts in by_group.items():
        total = sum(counts.values())
        print(f"{group:<24} {counts['PASS']}/{total} passed (FAIL={counts['FAIL']}, ERROR={counts['ERROR']})")

    problems = [r for r in records if r["status"] != "PASS"]
    if problems:
        print("\n=== Failures and errors ===")
        for r in problems:
            print(f"[{r['status']}] {r['id']}" + ("" if r["must_pass"] else " (not must-pass)"))
            if r["status"] == "ERROR":
                print(f"    {r['error']}")
            for message in r["failures"]:
                print(f"    - {message}")

    completed = [r for r in records if r["status"] != "ERROR"]
    if completed:
        avg = sum(r["total_latency_ms"] for r in completed) / len(completed)
        tokens = sum(r["combined_total_tokens"] or 0 for r in completed)
        print(f"\nAverage end-to-end latency: {avg:.0f} ms over {len(completed)} completed cases")
        print(f"Total tokens (router + triage, where reported): {tokens}")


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


def compute_gate(records: list[dict[str, Any]], min_rate: float | None = None) -> dict[str, Any]:
    """Pure gate logic (same rules as v1): 2 = no records, 1 = failure, 0 = pass."""
    must_pass = _status_counts([r for r in records if r["must_pass"]])
    rate_cases = _status_counts([r for r in records if not r["must_pass"]])
    overall = _status_counts(records)

    if must_pass["total"] == 0:
        must_pass_status = "N/A"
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


def _format_rate(counts: dict[str, Any]) -> str:
    if counts["total"] == 0:
        return "none selected"
    return f"{counts['passed']}/{counts['total']} passed ({counts['pass_rate']:.1%})"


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
        print(f"Min rate {gate['min_rate']:.1%}: {'MET' if gate['min_rate_met'] else 'NOT MET'}")
    if gate["overall"]["errors"] > 0:
        print("Any ERROR fails the gate.")


def save_report(
    records: list[dict[str, Any]],
    dataset: Path,
    gate: dict[str, Any],
    split: str,
    config: dict[str, Any],
) -> Path:
    """Write the full report under runs/ (git-ignored) and return its path."""
    RUNS_DIR.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = RUNS_DIR / f"eval_v2_{timestamp}.json"
    report = {
        "timestamp": timestamp,
        "dataset": str(dataset),
        "split": split,
        "config": config,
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


def print_dry_run(selected: list[dict[str, Any]], grounded: bool) -> None:
    print(f"Dry run: {len(selected)} case(s) selected. No API calls are made.\n")
    for case in selected:
        pdf = case["expect"].get("expect_pdf_attached")
        pdf_text = "unspecified" if pdf is None else ("yes" if pdf else "no")
        print(
            f"- {case['id']:<34} {case['group']:<24} {case['split']:<9} "
            f"must_pass={str(case['must_pass']):<5} outcome={case['expect']['outcome_type']:<12} pdf={pdf_text}"
        )
    expected_pdfs = sum(1 for c in selected if c["expect"].get("expect_pdf_attached") is True)
    if grounded:
        print(f"\nExpected PDF attachments: {expected_pdfs} of {len(selected)} case(s)")
    else:
        print("\n--no-grounding: no documents or PDFs will be loaded (0 expected attachments).")


def _rate_between_0_and_1(value: str) -> float:
    try:
        rate = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if not 0.0 <= rate <= 1.0:
        raise argparse.ArgumentTypeError(f"{value!r} must be between 0.0 and 1.0")
    return rate


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run v2 triage evals (live runs spend API credits).")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="Path to the v2 eval JSON.")
    parser.add_argument(
        "--split",
        choices=[*SPLITS, "all"],
        default=None,
        help="Split to run (default: dev; with --id and no --split, all splits are searched).",
    )
    parser.add_argument("--group", choices=GROUPS, help="Run only this group.")
    parser.add_argument("--id", help="Run only the case with this id.")
    parser.add_argument("--limit", type=int, help="Run at most N cases (after the other filters).")
    parser.add_argument(
        "--min-rate",
        type=_rate_between_0_and_1,
        default=None,
        help="Fail (exit 1) if the overall pass rate is below this value (0.0-1.0).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate and list the cases; no API calls.")
    parser.add_argument(
        "--no-grounding",
        action="store_true",
        help="Ablation: run with enable_grounding=False and skip retrieval/citation checks.",
    )
    parser.add_argument("--reasoning-effort", choices=["low", "medium", "high"], default=None)
    parser.add_argument("--router-reasoning-effort", choices=["none", "low"], default=None)
    args = parser.parse_args(argv)
    if args.split is None:
        args.split = "all" if args.id else "dev"
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cases = load_cases(args.dataset)
    problems = validate_cases(cases, load_catalog())
    if problems:
        print("Invalid eval dataset:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    selected = select_cases(cases, args.group, args.limit, args.split, args.id)
    if not selected:
        print("No cases selected (check --split / --group / --id / --limit).", file=sys.stderr)
        return 2

    grounded = not args.no_grounding
    if args.dry_run:
        print_dry_run(selected, grounded)
        return 0

    from src.v2.agent import run_triage  # lazy: building the OpenAI client needs the API key

    extra: dict[str, Any] = {"enable_grounding": grounded}
    if args.reasoning_effort:
        extra["reasoning_effort"] = args.reasoning_effort
    if args.router_reasoning_effort:
        extra["router_reasoning_effort"] = args.router_reasoning_effort
    if not grounded:
        print("ABLATION: --no-grounding (no router, documents or PDFs; retrieval checks are skipped).")

    def triage(text: str) -> Any:
        return run_triage(text, **extra)

    records = []
    for i, case in enumerate(selected, start=1):
        record = run_case(case, triage, grounded=grounded)
        print(f"[{i}/{len(selected)}] {case['id']}: {record['status']}")
        records.append(record)

    print_summary(records)
    gate = compute_gate(records, args.min_rate)
    print_gate(gate)
    config = {**extra, "dataset_cases": len(cases), "id": args.id, "group": args.group, "limit": args.limit}
    print(f"\nReport saved to {save_report(records, args.dataset, gate, args.split, config)}")
    return gate["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
