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
    evaluate_case,
    run_case,
    select_cases,
)

EXPECTED_GROUP_SIZES = {
    "safety_critical": 4,
    "no_overtrigger": 4,
    "single_domain": 5,
    "multi_domain": 4,
    "sparse_evidence": 4,
}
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


# --- dataset structure ------------------------------------------------------
@pytest.fixture(scope="module")
def cases() -> list[dict]:
    with open(DEFAULT_DATASET, encoding="utf-8") as f:
        return json.load(f)


def test_dataset_has_21_cases_with_unique_ids(cases):
    assert len(cases) == 21
    assert len({c["id"] for c in cases}) == 21


def test_dataset_group_sizes(cases):
    assert Counter(c["group"] for c in cases) == EXPECTED_GROUP_SIZES


def test_dataset_required_fields_and_literals(cases):
    categories = set(get_args(Category))
    for case in cases:
        assert {"id", "group", "format", "input", "expect"} <= case.keys(), case["id"]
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
