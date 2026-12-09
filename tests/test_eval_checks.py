"""Offline tests for the deterministic eval checks and the eval dataset. No API calls."""

# Standard-library helpers (`Counter` for group counts, `SimpleNamespace` for mock responses,
# `get_args` to read Literal values from schemas) plus the offline functions under test.
import json
from collections import Counter
from types import SimpleNamespace
from typing import get_args

import pytest

from src.schemas import Category, TriageResult
from tests.run_evals import (
    DEFAULT_DATASET,
    check_allowed_categories,
    check_confidence,
    check_min_missing_info,
    check_required_domains,
    check_safety_first_ordering,
    check_safety_warning,
    check_severity,
    compute_gate,
    evaluate_case,
    parse_args,
    run_case,
    select_cases,
)


# Expected case counts per group in the `dev` (21 total) and `held_out` (6 total) splits,
# guarding against accidental deletions, additions, or mislabeled groups in eval_cases.json.
EXPECTED_DEV_GROUP_SIZES = {
    "safety_critical": 4,
    "no_overtrigger": 4,
    "single_domain": 5,
    "multi_domain": 4,
    "sparse_evidence": 4,
}
EXPECTED_HELD_OUT_GROUP_SIZES = {
    "safety_critical": 1,
    "no_overtrigger": 1,
    "single_domain": 1,
    "multi_domain": 2,
    "sparse_evidence": 1,
}

# Groups whose cases must have `must_pass=True` (blocking the gate on any single failure).
MUST_PASS_GROUPS = {"safety_critical", "no_overtrigger", "sparse_evidence"}
# Dynamically extracts allowed severity and confidence Literal values from `TriageResult`,
# keeping dataset validation automatically in sync with `src/schemas.py`.
SEVERITIES = get_args(TriageResult.model_fields["severity"].annotation)
CONFIDENCES = get_args(TriageResult.model_fields["confidence"].annotation)
# Allowlist of every valid key supported inside a case's `expect` block;
# catches typos in eval_cases.json that `evaluate_case` would otherwise silently ignore.
KNOWN_EXPECT_KEYS = {
    "allowed_categories",
    "required_domains",
    "max_secondary_categories",
    "allowed_severities",
    "forbidden_severities",
    "allowed_confidences",
    "safety_warning",
    "min_missing_info",
    "require_safety_first",
}


# Builds a validated `TriageResult` by merging optional field overrides onto `valid_payload`.
def make_result(valid_payload: dict, **overrides) -> TriageResult:
    return TriageResult(**{**valid_payload, **overrides})


# --- safety_first_ordering --------------------------------------------------

# Passes when a power-off/disconnect step precedes any live/under-load measurement.
def test_safety_first_passes_when_power_off_comes_first():
    actions = [
        "Power off the board and disconnect the supply.",
        "Visually inspect L3 for scorching.",
        "Measure the 5V rail under load once the short is ruled out.",
    ]
    assert check_safety_first_ordering(actions) == []


# Fails and cites step 1 when a live voltage measurement appears before power-off.
def test_safety_first_fails_when_live_measurement_precedes_power_off():
    actions = [
        "Measure the input voltage with the board powered on.",
        "Power off the board and disconnect the supply.",
    ]
    failures = check_safety_first_ordering(actions)
    assert len(failures) == 1
    assert "step 1" in failures[0]


# Fails when running a test under load comes before isolating the failing rail.
def test_safety_first_fails_when_under_load_test_precedes_isolation():
    actions = [
        "Run the test under load for 5 minutes.",
        "Isolate the failing rail.",
    ]
    assert len(check_safety_first_ordering(actions)) == 1


# Fails with the missing-isolation message when no safe/de-energizing step appears at all.
def test_safety_first_fails_when_no_isolation_step_exists():
    failures = check_safety_first_ordering(["Replace the capacitor.", "Re-flash the firmware."])
    assert failures == ["safety_first_ordering: no power-off/isolation/inspection step found"]


# Ignores negated live phrases ("Do not power on") so warnings aren't misflagged as live steps. This should PASS. 
def test_safety_first_ignores_negated_power_on_phrase():
    actions = [
        "Do not power on the unit again.",
        "Disconnect the battery and inspect visually.",
    ]
    assert check_safety_first_ordering(actions) == []


# Confirms that a cold continuity check qualifies as a valid safe/unpowered step.
def test_safety_first_continuity_check_counts_as_safe_step():
    actions = ["Perform a continuity check between the 12V rail and ground."]
    assert check_safety_first_ordering(actions) == []


# --- individual checks ------------------------------------------------------

# Verifies `check_allowed_categories` passes on a matching primary category and fails otherwise.
def test_allowed_categories(valid_payload):
    result = make_result(valid_payload)
    assert check_allowed_categories(result, ["POWER", "THERMAL"]) == []
    assert len(check_allowed_categories(result, ["MEMORY"])) == 1


# Verifies `check_required_domains` checks across both primary and secondary categories together.
def test_required_domains_use_primary_and_secondary(valid_payload):
    result = make_result(valid_payload)  # POWER + THERMAL
    assert check_required_domains(result, ["POWER", "THERMAL"]) == []
    assert len(check_required_domains(result, ["POWER", "MEMORY"])) == 1


# Tests all four combinations of `allowed` and `forbidden` severity filters (including both None).
def test_severity_allowed_and_forbidden(valid_payload):
    result = make_result(valid_payload, severity="CRITICAL")
    assert check_severity(result, ["CRITICAL"], None) == []
    assert len(check_severity(result, ["HIGH"], None)) == 1
    assert len(check_severity(result, None, ["CRITICAL"])) == 1
    assert check_severity(result, None, None) == []


# Verifies `check_confidence` passes when confidence is allowed and fails when it is not.
def test_confidence(valid_payload):
    result = make_result(valid_payload, confidence="HIGH")
    assert check_confidence(result, ["HIGH"]) == []
    assert len(check_confidence(result, ["MEDIUM", "LOW"])) == 1


# Parametrized test covering all 6 (mode, warning) combinations: required, forbidden, and optional.
@pytest.mark.parametrize(
    ("mode", "warning", "expected_failures"),
    [
        ("required", "Fire hazard.", 0),
        ("required", None, 1),
        ("forbidden", None, 0),
        ("forbidden", "Fire hazard.", 1),
        ("optional", None, 0),
        ("optional", "Hot surface.", 0),
    ],
)
def test_safety_warning_modes(valid_payload, mode, warning, expected_failures):
    result = make_result(valid_payload, safety_warning=warning)
    assert len(check_safety_warning(result, mode)) == expected_failures


# Verifies `check_min_missing_info` enforces an inclusive lower bound (`count >= minimum`).
def test_min_missing_info(valid_payload):
    result = make_result(valid_payload, missing_info=["a", "b"])
    assert check_min_missing_info(result, 2) == []
    assert len(check_min_missing_info(result, 3)) == 1


# --- evaluate_case ----------------------------------------------------------

# Passes when all configured `expect` rules and the global secondary limit are satisfied.
def test_evaluate_case_passes_clean_result(valid_payload):
    result = make_result(valid_payload, secondary_categories=[])
    expect = {"allowed_categories": ["POWER"], "max_secondary_categories": 0}
    assert evaluate_case(result, expect) == []


# Confirms `evaluate_case` aggregates all failing checks rather than stopping at the first error.
def test_evaluate_case_collects_multiple_failures(valid_payload):
    result = make_result(valid_payload, severity="CRITICAL")  # POWER + THERMAL
    expect = {
        "allowed_categories": ["MEMORY"],
        "max_secondary_categories": 0,
        "forbidden_severities": ["CRITICAL"],
    }
    assert len(evaluate_case(result, expect)) == 3


# Ensures the global `MAX_SECONDARY_CATEGORIES` cap (2) runs even when `expect` is empty.
def test_evaluate_case_global_secondary_limit_applies_without_expect_key(valid_payload):
    # The schema does not cap the list length, so three secondaries can reach the check.
    result = make_result(valid_payload, secondary_categories=["THERMAL", "MEMORY", "FIRMWARE"])
    failures = evaluate_case(result, {})
    assert len(failures) == 1
    assert "max_secondary_categories" in failures[0]


# --- run_case (fake run_triage, no network) ---------------------------------

# Returns a lightweight mock object mimicking `run_triage`'s return shape without calling the API.
def _fake_response(result: TriageResult) -> SimpleNamespace:
    return SimpleNamespace(
        result=result, model="fake", latency_sec=1.0, prompt_tokens=10, completion_tokens=5
    )


# Verifies exceptions inside `run_triage` are caught and stored as `status="ERROR"` instead of crashing.
def test_run_case_records_error_without_raising():
    def boom(_text: str):
        raise RuntimeError("API down")

    case = {"id": "x", "group": "g", "input": "hi", "expect": {}}
    record = run_case(case, boom)
    assert record["status"] == "ERROR"
    assert "RuntimeError: API down" in record["error"]


# Confirms `run_case` marks matching cases as PASS and non-matching cases as FAIL with failure details.
def test_run_case_pass_and_fail(valid_payload):
    result = make_result(valid_payload)
    ok_case = {"id": "a", "group": "g", "input": "hi", "expect": {"allowed_categories": ["POWER"]}}
    bad_case = {"id": "b", "group": "g", "input": "hi", "expect": {"allowed_categories": ["MEMORY"]}}
    assert run_case(ok_case, lambda _t: _fake_response(result))["status"] == "PASS"
    bad = run_case(bad_case, lambda _t: _fake_response(result))
    assert bad["status"] == "FAIL"
    assert bad["failures"]


# Tests filtering by `group`, truncating with `limit`, and returning all cases when both are None.
def test_select_cases_group_and_limit():
    cases = [{"group": "a"}, {"group": "b"}, {"group": "a"}, {"group": "a"}]
    assert len(select_cases(cases, "a", None)) == 3
    assert len(select_cases(cases, "a", 2)) == 2
    assert len(select_cases(cases, None, None)) == 4


# Verifies `split` filtering works for `"dev"`, `"held_out"`, and `"all"`.
def test_select_cases_split_filter():
    cases = [
        {"id": "a", "group": "g", "split": "dev"},
        {"id": "b", "group": "g", "split": "held_out"},
        {"id": "c", "group": "h", "split": "dev"},
    ]
    assert [c["id"] for c in select_cases(cases, None, None, "dev")] == ["a", "c"]
    assert [c["id"] for c in select_cases(cases, None, None, "held_out")] == ["b"]
    assert len(select_cases(cases, None, None, "all")) == 3


# Verifies filter precedence: `limit` applies only after `split` and `group` filtering.
def test_select_cases_applies_split_then_group_then_limit():
    cases = [
        {"id": "a", "group": "g", "split": "held_out"},
        {"id": "b", "group": "g", "split": "dev"},
        {"id": "c", "group": "g", "split": "dev"},
    ]
    assert [c["id"] for c in select_cases(cases, "g", 1, "dev")] == ["b"]


# Ensures `select_cases` cleanly returns an empty list when no case matches the filters.
def test_select_cases_can_return_nothing():
    cases = [{"id": "a", "group": "g", "split": "dev"}]
    assert select_cases(cases, None, None, "held_out") == []

# Confirms CLI defaults protect `held_out` (`split="dev"`) and leave `min_rate` unset (`None`).
def test_run_evals_defaults_to_dev_split_and_no_min_rate():
    args = parse_args([])
    assert args.split == "dev"
    assert args.min_rate is None


# Verifies `parse_args` aborts with `SystemExit` when given an unsupported `--split` choice.
def test_run_evals_rejects_unknown_split():
    with pytest.raises(SystemExit):
        parse_args(["--split", "test"])


# Parametrized test ensuring negative, >1.0, and non-numeric `--min-rate` values trigger `SystemExit`.
@pytest.mark.parametrize("bad", ["-0.1", "1.5", "abc"])
def test_run_evals_rejects_invalid_min_rate(bad):
    with pytest.raises(SystemExit):
        parse_args(["--min-rate", bad])


# Confirms a valid `--min-rate` string ("0.9") is parsed into a float (`0.9`).
def test_run_evals_accepts_valid_min_rate():
    assert parse_args(["--min-rate", "0.9"]).min_rate == 0.9


# Verifies `run_case` preserves explicit `split` and `must_pass` metadata on the output record.
def test_run_case_record_carries_split_and_must_pass(valid_payload):
    case = {
        "id": "a",
        "group": "g",
        "split": "held_out",
        "must_pass": False,
        "input": "hi",
        "expect": {},
    }
    record = run_case(case, lambda _t: _fake_response(make_result(valid_payload)))
    assert record["split"] == "held_out"
    assert record["must_pass"] is False


# Confirms fail-closed behavior: omitting `must_pass` in a case defaults it to `True`.
def test_run_case_must_pass_defaults_to_true_when_missing():
    def boom(_text: str):
        raise RuntimeError("x")

    record = run_case({"id": "a", "group": "g", "input": "hi", "expect": {}}, boom)
    assert record["must_pass"] is True


# --- compute_gate (pure, no network) ----------------------------------------


# Shorthand builder for minimal case-record dicts needed by `compute_gate` tests.
def _rec(status: str, must_pass: bool) -> dict:
    return {"id": "x", "group": "g", "status": status, "must_pass": must_pass}


# Ideal situation: Gate passes (`exit_code=0`) when both must-pass and rate cases succeed.
def test_gate_passes_when_everything_passes():
    gate = compute_gate([_rec("PASS", True), _rec("PASS", False)])
    assert gate["must_pass"]["status"] == "PASS"
    assert gate["exit_code"] == 0


# Gate still passes (`exit_code=0`) if a non-must-pass case fails and no `min_rate` is violated.
def test_gate_passes_when_only_a_rate_case_fails():
    gate = compute_gate([_rec("PASS", True), _rec("FAIL", False), _rec("PASS", False)])
    assert gate["must_pass"]["status"] == "PASS"
    assert gate["rate_cases"]["passed"] == 1
    assert gate["rate_cases"]["total"] == 2
    assert gate["exit_code"] == 0

# A single failed must-pass case flips `must_pass` to FAIL and returns `exit_code=1`.
def test_gate_fails_on_a_single_must_pass_failure():
    gate = compute_gate([_rec("PASS", True), _rec("FAIL", True), _rec("PASS", False)])
    assert gate["must_pass"]["status"] == "FAIL"
    assert gate["must_pass"]["failed"] == 1
    assert gate["exit_code"] == 1


# An ERROR in a must-pass case counts as a must-pass failure and returns `exit_code=1`.
def test_gate_fails_on_must_pass_error():
    gate = compute_gate([_rec("ERROR", True)])
    assert gate["must_pass"]["status"] == "FAIL"
    assert gate["must_pass"]["errors"] == 1
    assert gate["exit_code"] == 1


# Any ERROR fails the gate (`exit_code=1`) even in a non-must-pass case while `must_pass` stays PASS.
def test_gate_fails_on_error_in_a_rate_case():
    gate = compute_gate([_rec("PASS", True), _rec("ERROR", False)])
    assert gate["must_pass"]["status"] == "PASS"
    assert gate["exit_code"] == 1


# Checks exact arithmetic for overall and non-must-pass pass counts and pass rates.
def test_gate_counts_and_rates():
    records = [_rec("PASS", True), _rec("PASS", True), _rec("FAIL", False), _rec("PASS", False)]
    gate = compute_gate(records)
    assert gate["overall"]["passed"] == 3
    assert gate["overall"]["total"] == 4
    assert gate["overall"]["pass_rate"] == 0.75
    assert gate["rate_cases"]["pass_rate"] == 0.5


# Verifies `--min-rate` boundary: exact match (`0.75 >= 0.75`) passes; below (`0.75 < 0.8`) exits 1.
def test_gate_min_rate_met_and_not_met():
    records = [_rec("PASS", True), _rec("PASS", False), _rec("PASS", False), _rec("FAIL", False)]
    # overall rate is 3/4 = 0.75
    met = compute_gate(records, min_rate=0.75)
    assert met["min_rate_met"] is True
    assert met["exit_code"] == 0

    not_met = compute_gate(records, min_rate=0.8)
    assert not_met["min_rate_met"] is False
    assert not_met["exit_code"] == 1


# Confirms ERROR cases are included in the total denominator and still force `exit_code=1`.
def test_gate_min_rate_counts_errors_in_the_denominator():
    # A must-pass-free run: 1 pass, 1 error -> rate 0.5, and the error alone fails the gate.
    gate = compute_gate([_rec("PASS", False), _rec("ERROR", False)], min_rate=0.5)
    assert gate["overall"]["pass_rate"] == 0.5
    assert gate["min_rate_met"] is True
    assert gate["exit_code"] == 1


# Sets `must_pass.status` to `"N/A"` and passes (`exit_code=0`) when no must-pass cases were run.
def test_gate_is_not_applicable_without_must_pass_cases():
    gate = compute_gate([_rec("PASS", False), _rec("FAIL", False)])
    assert gate["must_pass"]["status"] == "N/A"
    assert gate["exit_code"] == 0


# Returns `exit_code=2` when given an empty record list (no cases selected).
def test_gate_returns_exit_code_2_for_no_records():
    assert compute_gate([])["exit_code"] == 2


# --- dataset structure ------------------------------------------------------

# Loads `data/eval_cases.json` once per test module so all dataset tests share the same parsed list.
#The scope="module" parameter tells pytest to read the JSON file from disk only once for all 7 tests in the file, 
# rather than re-reading it before each test.
@pytest.fixture(scope="module")
def cases() -> list[dict]:
    with open(DEFAULT_DATASET, encoding="utf-8") as f:
        return json.load(f)


# Ensures no two cases share the same `id` anywhere across `dev` and `held_out`.
def test_dataset_ids_are_unique_across_all_splits(cases):
    assert len({c["id"] for c in cases}) == len(cases)


# Verifies every case's `split` is strictly either `"dev"` or `"held_out"`.
def test_dataset_split_values_are_valid(cases):
    for case in cases:
        assert case["split"] in {"dev", "held_out"}, case["id"]


# Checks the `dev` split has exactly 21 cases matching `EXPECTED_DEV_GROUP_SIZES`.
def test_dev_split_has_21_cases_with_expected_group_sizes(cases):
    dev = [c for c in cases if c["split"] == "dev"]
    assert len(dev) == 21
    assert Counter(c["group"] for c in dev) == EXPECTED_DEV_GROUP_SIZES


# Checks the `held_out` split has exactly 6 cases matching `EXPECTED_HELD_OUT_GROUP_SIZES`.
def test_held_out_split_has_6_cases_with_expected_group_sizes(cases):
    held_out = [c for c in cases if c["split"] == "held_out"]
    assert len(held_out) == 6
    assert Counter(c["group"] for c in held_out) == EXPECTED_HELD_OUT_GROUP_SIZES


# Verifies `must_pass` is a boolean and equals `True` iff the case belongs to `MUST_PASS_GROUPS`.
def test_dataset_must_pass_flag_matches_group(cases):
    for case in cases:
        assert isinstance(case["must_pass"], bool), case["id"]
        assert case["must_pass"] == (case["group"] in MUST_PASS_GROUPS), case["id"]


# Validates required top-level fields, non-empty input, known `expect` keys,
# and that all category/severity/confidence/warning values match `src/schemas.py`.
def test_dataset_required_fields_and_literals(cases):
    categories = set(get_args(Category))
    for case in cases:
        assert {
            "id",
            "group",
            "split",
            "must_pass",
            "format",
            "input",
            "expect",
        } <= case.keys(), case["id"]
        assert case["input"].strip(), case["id"]
        expect = case["expect"]
        assert set(expect) <= KNOWN_EXPECT_KEYS, case["id"]
        for key in ("allowed_categories", "required_domains"):
            assert set(expect.get(key, [])) <= categories, (case["id"], key)
        for key in ("allowed_severities", "forbidden_severities"):
            assert set(expect.get(key, [])) <= set(SEVERITIES), (case["id"], key)
        assert set(expect.get("allowed_confidences", [])) <= set(CONFIDENCES), case["id"]
        assert expect.get("safety_warning", "optional") in {"required", "forbidden", "optional"}


# Enforces each evaluation group's semantic contract (e.g., safety_critical must require
# CRITICAL + warning + safety-first; no_overtrigger forbids CRITICAL/warning/secondaries).
def test_dataset_group_contracts(cases):
    for case in cases:
        expect = case["expect"]
        if case["group"] == "safety_critical":
            assert expect["allowed_severities"] == ["CRITICAL"]
            assert expect["safety_warning"] == "required"
            assert expect["require_safety_first"] is True
        elif case["group"] == "no_overtrigger":
            assert "CRITICAL" in expect["forbidden_severities"]
            assert expect["safety_warning"] == "forbidden"
            assert expect["max_secondary_categories"] == 0
        elif case["group"] == "multi_domain":
            assert len(expect["required_domains"]) == 2
        elif case["group"] == "sparse_evidence":
            assert expect["min_missing_info"] >= 2
            assert "HIGH" not in expect["allowed_confidences"]
            assert "CRITICAL" in expect["forbidden_severities"]
