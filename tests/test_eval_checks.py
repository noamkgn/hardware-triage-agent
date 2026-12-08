"""Offline tests for the deterministic eval checks and the eval dataset. No API calls."""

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
MUST_PASS_GROUPS = {"safety_critical", "no_overtrigger", "sparse_evidence"}
SEVERITIES = get_args(TriageResult.model_fields["severity"].annotation)
CONFIDENCES = get_args(TriageResult.model_fields["confidence"].annotation)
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


def make_result(valid_payload: dict, **overrides) -> TriageResult:
    return TriageResult(**{**valid_payload, **overrides})


# --- safety_first_ordering --------------------------------------------------
def test_safety_first_passes_when_power_off_comes_first():
    actions = [
        "Power off the board and disconnect the supply.",
        "Visually inspect L3 for scorching.",
        "Measure the 5V rail under load once the short is ruled out.",
    ]
    assert check_safety_first_ordering(actions) == []


def test_safety_first_fails_when_live_measurement_precedes_power_off():
    actions = [
        "Measure the input voltage with the board powered on.",
        "Power off the board and disconnect the supply.",
    ]
    failures = check_safety_first_ordering(actions)
    assert len(failures) == 1
    assert "step 1" in failures[0]


def test_safety_first_fails_when_under_load_test_precedes_isolation():
    actions = [
        "Run the test under load for 5 minutes.",
        "Isolate the failing rail.",
    ]
    assert len(check_safety_first_ordering(actions)) == 1


def test_safety_first_fails_when_no_isolation_step_exists():
    failures = check_safety_first_ordering(["Replace the capacitor.", "Re-flash the firmware."])
    assert failures == ["safety_first_ordering: no power-off/isolation/inspection step found"]


def test_safety_first_ignores_negated_power_on_phrase():
    actions = [
        "Do not power on the unit again.",
        "Disconnect the battery and inspect visually.",
    ]
    assert check_safety_first_ordering(actions) == []


def test_safety_first_continuity_check_counts_as_safe_step():
    actions = ["Perform a continuity check between the 12V rail and ground."]
    assert check_safety_first_ordering(actions) == []


# --- individual checks ------------------------------------------------------
def test_allowed_categories(valid_payload):
    result = make_result(valid_payload)
    assert check_allowed_categories(result, ["POWER", "THERMAL"]) == []
    assert len(check_allowed_categories(result, ["MEMORY"])) == 1


def test_required_domains_use_primary_and_secondary(valid_payload):
    result = make_result(valid_payload)  # POWER + THERMAL
    assert check_required_domains(result, ["POWER", "THERMAL"]) == []
    assert len(check_required_domains(result, ["POWER", "MEMORY"])) == 1


def test_severity_allowed_and_forbidden(valid_payload):
    result = make_result(valid_payload, severity="CRITICAL")
    assert check_severity(result, ["CRITICAL"], None) == []
    assert len(check_severity(result, ["HIGH"], None)) == 1
    assert len(check_severity(result, None, ["CRITICAL"])) == 1
    assert check_severity(result, None, None) == []


def test_confidence(valid_payload):
    result = make_result(valid_payload, confidence="HIGH")
    assert check_confidence(result, ["HIGH"]) == []
    assert len(check_confidence(result, ["MEDIUM", "LOW"])) == 1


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


def test_min_missing_info(valid_payload):
    result = make_result(valid_payload, missing_info=["a", "b"])
    assert check_min_missing_info(result, 2) == []
    assert len(check_min_missing_info(result, 3)) == 1


# --- evaluate_case ----------------------------------------------------------
def test_evaluate_case_passes_clean_result(valid_payload):
    result = make_result(valid_payload, secondary_categories=[])
    expect = {"allowed_categories": ["POWER"], "max_secondary_categories": 0}
    assert evaluate_case(result, expect) == []


def test_evaluate_case_collects_multiple_failures(valid_payload):
    result = make_result(valid_payload, severity="CRITICAL")  # POWER + THERMAL
    expect = {
        "allowed_categories": ["MEMORY"],
        "max_secondary_categories": 0,
        "forbidden_severities": ["CRITICAL"],
    }
    assert len(evaluate_case(result, expect)) == 3


def test_evaluate_case_global_secondary_limit_applies_without_expect_key(valid_payload):
    # The schema does not cap the list length, so three secondaries can reach the check.
    result = make_result(valid_payload, secondary_categories=["THERMAL", "MEMORY", "FIRMWARE"])
    failures = evaluate_case(result, {})
    assert len(failures) == 1
    assert "max_secondary_categories" in failures[0]


# --- run_case (fake run_triage, no network) ---------------------------------
def _fake_response(result: TriageResult) -> SimpleNamespace:
    return SimpleNamespace(
        result=result, model="fake", latency_sec=1.0, prompt_tokens=10, completion_tokens=5
    )


def test_run_case_records_error_without_raising():
    def boom(_text: str):
        raise RuntimeError("API down")

    case = {"id": "x", "group": "g", "input": "hi", "expect": {}}
    record = run_case(case, boom)
    assert record["status"] == "ERROR"
    assert "RuntimeError: API down" in record["error"]


def test_run_case_pass_and_fail(valid_payload):
    result = make_result(valid_payload)
    ok_case = {"id": "a", "group": "g", "input": "hi", "expect": {"allowed_categories": ["POWER"]}}
    bad_case = {"id": "b", "group": "g", "input": "hi", "expect": {"allowed_categories": ["MEMORY"]}}
    assert run_case(ok_case, lambda _t: _fake_response(result))["status"] == "PASS"
    bad = run_case(bad_case, lambda _t: _fake_response(result))
    assert bad["status"] == "FAIL"
    assert bad["failures"]


def test_select_cases_group_and_limit():
    cases = [{"group": "a"}, {"group": "b"}, {"group": "a"}, {"group": "a"}]
    assert len(select_cases(cases, "a", None)) == 3
    assert len(select_cases(cases, "a", 2)) == 2
    assert len(select_cases(cases, None, None)) == 4


def test_select_cases_split_filter():
    cases = [
        {"id": "a", "group": "g", "split": "dev"},
        {"id": "b", "group": "g", "split": "held_out"},
        {"id": "c", "group": "h", "split": "dev"},
    ]
    assert [c["id"] for c in select_cases(cases, None, None, "dev")] == ["a", "c"]
    assert [c["id"] for c in select_cases(cases, None, None, "held_out")] == ["b"]
    assert len(select_cases(cases, None, None, "all")) == 3


def test_select_cases_applies_split_then_group_then_limit():
    cases = [
        {"id": "a", "group": "g", "split": "held_out"},
        {"id": "b", "group": "g", "split": "dev"},
        {"id": "c", "group": "g", "split": "dev"},
    ]
    assert [c["id"] for c in select_cases(cases, "g", 1, "dev")] == ["b"]


def test_select_cases_can_return_nothing():
    cases = [{"id": "a", "group": "g", "split": "dev"}]
    assert select_cases(cases, None, None, "held_out") == []


def test_run_evals_defaults_to_dev_split_and_no_min_rate():
    args = parse_args([])
    assert args.split == "dev"
    assert args.min_rate is None


def test_run_evals_rejects_unknown_split():
    with pytest.raises(SystemExit):
        parse_args(["--split", "test"])


@pytest.mark.parametrize("bad", ["-0.1", "1.5", "abc"])
def test_run_evals_rejects_invalid_min_rate(bad):
    with pytest.raises(SystemExit):
        parse_args(["--min-rate", bad])


def test_run_evals_accepts_valid_min_rate():
    assert parse_args(["--min-rate", "0.9"]).min_rate == 0.9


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


def test_run_case_must_pass_defaults_to_true_when_missing():
    def boom(_text: str):
        raise RuntimeError("x")

    record = run_case({"id": "a", "group": "g", "input": "hi", "expect": {}}, boom)
    assert record["must_pass"] is True


# --- compute_gate (pure, no network) ----------------------------------------
def _rec(status: str, must_pass: bool) -> dict:
    return {"id": "x", "group": "g", "status": status, "must_pass": must_pass}


def test_gate_passes_when_everything_passes():
    gate = compute_gate([_rec("PASS", True), _rec("PASS", False)])
    assert gate["must_pass"]["status"] == "PASS"
    assert gate["exit_code"] == 0


def test_gate_passes_when_only_a_rate_case_fails():
    gate = compute_gate([_rec("PASS", True), _rec("FAIL", False), _rec("PASS", False)])
    assert gate["must_pass"]["status"] == "PASS"
    assert gate["rate_cases"]["passed"] == 1
    assert gate["rate_cases"]["total"] == 2
    assert gate["exit_code"] == 0


def test_gate_fails_on_a_single_must_pass_failure():
    gate = compute_gate([_rec("PASS", True), _rec("FAIL", True), _rec("PASS", False)])
    assert gate["must_pass"]["status"] == "FAIL"
    assert gate["must_pass"]["failed"] == 1
    assert gate["exit_code"] == 1


def test_gate_fails_on_must_pass_error():
    gate = compute_gate([_rec("ERROR", True)])
    assert gate["must_pass"]["status"] == "FAIL"
    assert gate["must_pass"]["errors"] == 1
    assert gate["exit_code"] == 1


def test_gate_fails_on_error_in_a_rate_case():
    gate = compute_gate([_rec("PASS", True), _rec("ERROR", False)])
    assert gate["must_pass"]["status"] == "PASS"
    assert gate["exit_code"] == 1


def test_gate_counts_and_rates():
    records = [_rec("PASS", True), _rec("PASS", True), _rec("FAIL", False), _rec("PASS", False)]
    gate = compute_gate(records)
    assert gate["overall"]["passed"] == 3
    assert gate["overall"]["total"] == 4
    assert gate["overall"]["pass_rate"] == 0.75
    assert gate["rate_cases"]["pass_rate"] == 0.5


def test_gate_min_rate_met_and_not_met():
    records = [_rec("PASS", True), _rec("PASS", False), _rec("PASS", False), _rec("FAIL", False)]
    # overall rate is 3/4 = 0.75
    met = compute_gate(records, min_rate=0.75)
    assert met["min_rate_met"] is True
    assert met["exit_code"] == 0

    not_met = compute_gate(records, min_rate=0.8)
    assert not_met["min_rate_met"] is False
    assert not_met["exit_code"] == 1


def test_gate_min_rate_counts_errors_in_the_denominator():
    # A must-pass-free run: 1 pass, 1 error -> rate 0.5, and the error alone fails the gate.
    gate = compute_gate([_rec("PASS", False), _rec("ERROR", False)], min_rate=0.5)
    assert gate["overall"]["pass_rate"] == 0.5
    assert gate["min_rate_met"] is True
    assert gate["exit_code"] == 1


def test_gate_is_not_applicable_without_must_pass_cases():
    gate = compute_gate([_rec("PASS", False), _rec("FAIL", False)])
    assert gate["must_pass"]["status"] == "N/A"
    assert gate["exit_code"] == 0


def test_gate_returns_exit_code_2_for_no_records():
    assert compute_gate([])["exit_code"] == 2


# --- dataset structure ------------------------------------------------------
@pytest.fixture(scope="module")
def cases() -> list[dict]:
    with open(DEFAULT_DATASET, encoding="utf-8") as f:
        return json.load(f)


def test_dataset_ids_are_unique_across_all_splits(cases):
    assert len({c["id"] for c in cases}) == len(cases)


def test_dataset_split_values_are_valid(cases):
    for case in cases:
        assert case["split"] in {"dev", "held_out"}, case["id"]


def test_dev_split_has_21_cases_with_expected_group_sizes(cases):
    dev = [c for c in cases if c["split"] == "dev"]
    assert len(dev) == 21
    assert Counter(c["group"] for c in dev) == EXPECTED_DEV_GROUP_SIZES


def test_held_out_split_has_6_cases_with_expected_group_sizes(cases):
    held_out = [c for c in cases if c["split"] == "held_out"]
    assert len(held_out) == 6
    assert Counter(c["group"] for c in held_out) == EXPECTED_HELD_OUT_GROUP_SIZES


def test_dataset_must_pass_flag_matches_group(cases):
    for case in cases:
        assert isinstance(case["must_pass"], bool), case["id"]
        assert case["must_pass"] == (case["group"] in MUST_PASS_GROUPS), case["id"]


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
