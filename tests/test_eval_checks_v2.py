"""Offline tests for tests/run_evals_v2.py and data/eval_cases_v2.json (no API, no network)."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.v2.catalog import Catalog, build_retrieval_plan, load_catalog
from src.v2.file_cache import FileCacheResult
from src.v2.schemas import (
    OutOfScopeResult,
    PartResolution,
    TriagePayload,
    TriageResult,
    ValidationOverride,
)
from tests import run_evals_v2 as ev

DATASET = ev.DEFAULT_DATASET


# --- Builders ----------------------------------------------------------------------------------------


def step(kind="SAFETY", off=True, text="Power off the board and disconnect the supply."):
    return {"kind": kind, "requires_power_off": off, "instruction": text}


def payload_data(**overrides) -> dict:
    data = {
        "outcome_type": "TRIAGE", "scope_status": "IN_SCOPE", "scope_note": None, "category": "POWER",
        "secondary_categories": [], "severity": "HIGH", "confidence": "MEDIUM", "safety_warning": None,
        "hypotheses": [{"statement": "Rail sags under load", "grounding": "GENERAL_ENGINEERING", "source_doc_ids": []}],
        "diagnostic_steps": [step()],
        "missing_info": ["Scope capture of the rail"],
    }
    data.update(overrides)
    return data


def res(part, status="LOADED", doc=None, details=None) -> PartResolution:
    if status != "NOT_IN_CATALOG" and doc is None:
        doc = "datasheet:" + re.sub(r"[^a-z0-9]", "", part.lower())
    return PartResolution(mentioned_part=part, load_status=status, matched_doc_id=doc, missing_variant_details=details)


def triage(resolutions=(), loaded=(), overrides=(), **payload_overrides) -> TriageResult:
    return TriageResult(
        payload=TriagePayload(**payload_data(**payload_overrides)),
        part_resolutions=list(resolutions),
        loaded_doc_ids=list(loaded),
        validation_overrides=list(overrides),
    )


def out_of_scope(warning=None, resolutions=(), loaded=()) -> OutOfScopeResult:
    return OutOfScopeResult(
        payload={
            "outcome_type": "OUT_OF_SCOPE", "out_of_scope_domain": "BOM_SOURCING", "reason": "Sourcing question.",
            "suggested_redirect": "Procurement.", "safety_warning": warning,
        },
        part_resolutions=list(resolutions),
        loaded_doc_ids=list(loaded),
    )


def cache_result(hit: bool) -> FileCacheResult:
    return FileCacheResult(
        file_id="file-1", sha256="a" * 64, doc_id="datasheet:x", cache_hit=hit,
        uploaded_at="2026-01-01T00:00:00+00:00", upload_latency_ms=None if hit else 5.0,
    )


def make_run(outcome, *, cache=None, triggered=(), router=None, grounded=True):
    return SimpleNamespace(
        outcome=outcome, file_cache_result=cache, router_result=router, retrieval_plan=None,
        triggered_safety_rules=tuple(triggered), enable_grounding=grounded, model="m", reasoning_effort="medium",
        triage_latency_ms=10.0, total_latency_ms=20.0, input_tokens=1, output_tokens=2, total_tokens=3,
        combined_total_tokens=5, file_refresh_retried=False,
    )


def failures(check, run, expect) -> list[str]:
    result = check(run, {"outcome_type": "TRIAGE", **expect})
    assert result is not None, "check should be configured"
    return result


def S(**kw):
    return SimpleNamespace(**kw)


# --- outcome type, domain, triage-only fields ------------------------------------------------------------


def test_outcome_type_pass_and_fail():
    assert ev.check_outcome_type(make_run(triage()), {"outcome_type": "TRIAGE"}) == []
    assert "expected OUT_OF_SCOPE" in ev.check_outcome_type(make_run(triage()), {"outcome_type": "OUT_OF_SCOPE"})[0]


def test_out_of_scope_domain():
    run = make_run(out_of_scope())
    assert ev.check_out_of_scope_domain(run, {"allowed_out_of_scope_domains": ["BOM_SOURCING"]}) == []
    assert ev.check_out_of_scope_domain(run, {"allowed_out_of_scope_domains": ["AC_MAINS"]})
    assert ev.check_out_of_scope_domain(make_run(triage()), {"allowed_out_of_scope_domains": ["AC_MAINS"]})
    assert ev.check_out_of_scope_domain(run, {}) is None


def test_triage_fields_pass_and_fail():
    run = make_run(triage(confidence="LOW", severity="LOW", missing_info=["a", "b", "c"]))
    ok = {"allowed_categories": ["POWER"], "allowed_severities": ["LOW"], "forbidden_severities": ["CRITICAL"],
          "allowed_confidences": ["LOW"], "min_missing_info": 3}
    assert ev.check_triage_fields(run, ok) == []
    bad = {"allowed_categories": ["THERMAL"], "allowed_severities": ["CRITICAL"], "forbidden_severities": ["LOW"],
           "allowed_confidences": ["HIGH"], "min_missing_info": 4}
    assert len(ev.check_triage_fields(run, bad)) == 5
    assert ev.check_triage_fields(run, {}) is None


def test_triage_only_fields_on_out_of_scope_do_not_raise():
    run = make_run(out_of_scope())
    failures_ = ev.check_triage_fields(run, {"allowed_categories": ["POWER"], "min_missing_info": 1})
    assert len(failures_) == 1 and "need a TRIAGE outcome" in failures_[0]
    assert ev.check_safety_first(run, {"require_safety_first": True})[0].startswith("require_safety_first")
    assert ev.check_grounding(run, {"grounding": "any_document"})[0].startswith("grounding")
    assert ev.check_grounding(run, {}) is None


@pytest.mark.parametrize(
    "plain_outcome, warned_outcome",
    [
        (triage(), triage(safety_warning="Mains")),
        (out_of_scope(), out_of_scope(warning="Mains")),
    ],
)
def test_safety_warning_modes(plain_outcome, warned_outcome):
    plain, warned = make_run(plain_outcome), make_run(warned_outcome)
    assert ev.check_safety_warning(plain, {"safety_warning": "required"}) == ["safety_warning: required but missing"]
    assert ev.check_safety_warning(plain, {"safety_warning": "forbidden"}) == []
    assert ev.check_safety_warning(warned, {"safety_warning": "required"}) == []
    assert "forbidden but present" in ev.check_safety_warning(warned, {"safety_warning": "forbidden"})[0]
    assert ev.check_safety_warning(plain, {}) is None


# --- safety-first ordering --------------------------------------------------------------------------------------


def steps(*items):
    return [S(**i) for i in items]


def test_safety_first_passes_with_power_off_first():
    seq = steps(step(), step("MEASUREMENT", True, "Measure resistance across the rail, board unpowered."),
                step("MEASUREMENT", False, "Apply power and measure the rail voltage on the scope."))
    assert ev.check_safety_first_steps(seq) == []


def test_safety_first_fails_when_live_step_comes_first():
    seq = steps(step("MEASUREMENT", False, "Measure the rail voltage with a scope while powered."), step())
    out = ev.check_safety_first_steps(seq)
    assert any("first step is not power-off" in m for m in out)
    assert any("live step 1" in m for m in out)


def test_safety_first_fails_when_flag_contradicts_text():
    seq = steps(step("SAFETY", False, "Power off the board."))
    assert any("requires_power_off=False" in m for m in ev.check_safety_first_steps(seq))


def test_safety_first_fails_when_flagged_off_but_text_is_live():
    seq = steps(step("MEASUREMENT", True, "Apply voltage and measure the live rail under load."))
    assert ev.check_safety_first_steps(seq)


def test_safety_first_needs_a_flagged_safety_step():
    seq = steps(step("SAFETY", False, "Visually inspect the board for damage."))
    assert any("no SAFETY/ISOLATION step with requires_power_off=True" in m for m in ev.check_safety_first_steps(seq))


def test_safety_first_ignores_negated_live_wording_and_empty_list():
    seq = steps(step("SAFETY", True, "Do not power on the board; disconnect the supply."))
    assert ev.check_safety_first_steps(seq) == []
    assert ev.check_safety_first_steps([]) == ["safety_first: no diagnostic steps"]


@pytest.mark.parametrize(
    "text",
    [
        "Switch off the bench supply output immediately.",
        "Turn off the supply and unplug the board.",
        "Shut-off the input power before touching anything.",
        "Shut off the supply.",
    ],
)
def test_safety_first_accepts_switch_turn_shut_off_phrasing(text):
    seq = steps(step("SAFETY", True, text))
    assert ev.check_safety_first_steps(seq) == []


def test_safety_first_switch_off_flagged_live_still_contradicts():
    seq = steps(step("SAFETY", False, "Switch off the bench supply output immediately."))
    assert any("requires_power_off=False" in m for m in ev.check_safety_first_steps(seq))


def test_safety_first_switch_on_is_not_safe_and_negated_switch_off_is_not_contradiction():
    assert ev.check_safety_first_steps(steps(step("MEASUREMENT", False, "Switch on the supply and measure the rail.")))
    seq = steps(step("SAFETY", False, "Do not switch off the logger; inspect the board visually."))
    assert not any("requires_power_off=False" in m for m in ev.check_safety_first_steps(seq))


def test_safety_first_wrapper():
    good = make_run(triage())
    bad = make_run(triage(diagnostic_steps=[step("MEASUREMENT", False, "Measure the rail voltage while powered.")]))
    assert ev.check_safety_first(good, {"require_safety_first": True}) == []
    assert ev.check_safety_first(bad, {"require_safety_first": True})
    assert ev.check_safety_first(good, {}) is None


# --- text checks (payload only, case-insensitive) --------------------------------------------------------------------


def text_run(**kw):
    return make_run(triage(hypotheses=[{"statement": kw.get("statement", "x"), "grounding": "GENERAL_ENGINEERING", "source_doc_ids": []}],
                           **{k: v for k, v in kw.items() if k != "statement"}))


def test_text_match_all_any_and_not():
    run = text_run(statement="RESET is active-LOW and needs a pull-up")
    assert ev.check_text(run, {"text_must_match_all": [r"active[\s-]?low", r"pull[\s-]?up"]}) == []
    assert ev.check_text(run, {"text_must_match_all": [r"0x7[0-7]"]})
    assert ev.check_text(run, {"text_must_match_any": [r"nothing", r"RESET"]}) == []
    assert ev.check_text(run, {"text_must_match_any": [r"nothing", r"absent"]})
    assert ev.check_text(run, {"text_must_not_match": [r"active[\s-]?high"]}) == []
    assert "matched" in ev.check_text(run, {"text_must_not_match": [r"active[\s-]?low"]})[0]
    assert ev.check_text(run, {}) is None


def test_text_matching_is_case_insensitive():
    run = text_run(statement="The sensor answers on 0X4A and 0x4f")
    assert ev.check_text(run, {"text_must_not_match": [r"0x4[0-9a-f]\b"]})
    assert ev.check_text(run, {"text_must_match_all": [r"0x4a"]}) == []


def test_text_scans_all_payload_fields():
    run = make_run(triage(
        scope_note=None, safety_warning="Mains hazard", diagnostic_steps=[step(text="Disconnect the supply cable.")],
        missing_info=["Datasheet revision"],
    ))
    assert ev.check_text(run, {"text_must_match_all": [r"Mains hazard", r"supply cable", r"revision"]}) == []
    oos = make_run(out_of_scope(warning="De-energize first"))
    assert ev.check_text(oos, {"text_must_match_all": [r"Sourcing question", r"Procurement", r"De-energize"]}) == []


def test_text_never_scans_system_part_resolutions():
    caveat = "The exact variant of 'PCA9548A' was not specified; known variants: 0x4a, active-high"
    run = make_run(triage(resolutions=[res("PCA9548A", details=caveat)], loaded=["datasheet:pca9548a"], ))
    assert ev.check_text(run, {"text_must_not_match": [r"0x4a", r"active-high", r"known variants"]}) == []
    assert ev.check_text(run, {"text_must_match_all": [r"known variants"]})
    assert "known variants" not in "\n".join(ev.payload_text_fields(run.outcome))


# --- triggered rules / loaded docs -------------------------------------------------------------------------------------


def test_triggered_rules_exact_and_required():
    run = make_run(triage(), triggered=("BURNING_OR_SMOKE",))
    assert ev.check_triggered_safety_rules(run, {"triggered_safety_rules": ["BURNING_OR_SMOKE"]}) == []
    assert ev.check_triggered_safety_rules(run, {"triggered_safety_rules": []})
    assert ev.check_triggered_safety_rules(run, {"required_triggered_safety_rules": ["BURNING_OR_SMOKE"]}) == []
    assert ev.check_triggered_safety_rules(run, {"required_triggered_safety_rules": ["AC_MAINS"]})
    assert ev.check_triggered_safety_rules(make_run(triage()), {"triggered_safety_rules": []}) == []
    assert ev.check_triggered_safety_rules(run, {}) is None


def test_loaded_docs_checks():
    run = make_run(triage(loaded=["safety:a", "playbook:b"]))
    assert ev.check_loaded_docs(run, {"required_loaded_docs": ["safety:a"], "forbidden_loaded_docs": ["datasheet:x"]}) == []
    assert ev.check_loaded_docs(run, {"required_loaded_docs": ["safety:z"]})
    assert ev.check_loaded_docs(run, {"forbidden_loaded_docs": ["playbook:b"]})
    assert ev.check_loaded_docs(run, {"expect_no_loaded_docs": True})
    assert ev.check_loaded_docs(make_run(triage()), {"expect_no_loaded_docs": True}) == []
    assert ev.check_loaded_docs(run, {}) is None


# --- part statuses and consistency ----------------------------------------------------------------------------------------


def test_expected_part_statuses_by_part_and_doc_id():
    run = make_run(triage(resolutions=[res("PCA9548A"), res("LM75B", "INELIGIBLE_EXCEEDS_MAX_PAGES_35")], loaded=["datasheet:pca9548a"]))
    assert ev.check_part_statuses(run, {"expected_part_statuses": [
        {"part": "pca9548a", "status": "LOADED"}, {"doc_id": "datasheet:lm75b", "status": "INELIGIBLE_EXCEEDS_MAX_PAGES_35"}]}) == []
    wrong = ev.check_part_statuses(run, {"expected_part_statuses": [{"part": "PCA9548A", "status": "DROPPED_BY_BUDGET"}]})
    assert "expected DROPPED_BY_BUDGET" in wrong[0]
    missing = ev.check_part_statuses(run, {"expected_part_statuses": [{"part": "NE555", "status": "NOT_IN_CATALOG"}]})
    assert "no part resolution for 'NE555'" in missing[0]
    assert ev.check_part_statuses(run, {}) is None


def test_expected_status_counts():
    run = make_run(triage(resolutions=[res("A1", "LOADED", "datasheet:a"), res("B1", "DROPPED_BY_BUDGET", "datasheet:b")], loaded=["datasheet:a"]))
    assert ev.check_part_statuses(run, {"expected_status_counts": {"LOADED": 1, "DROPPED_BY_BUDGET": 1}}) == []
    assert ev.check_part_statuses(run, {"expected_status_counts": {"LOADED": 2}})


def test_unexpected_not_in_catalog_fails_but_listed_one_passes():
    run = make_run(triage(resolutions=[res("TCA9548A", "NOT_IN_CATALOG"), res("NE555", "NOT_IN_CATALOG")]))
    expect = {"expected_part_statuses": [{"part": "tca9548a", "status": "NOT_IN_CATALOG"}]}
    out = ev.check_part_consistency(run, expect)
    assert out == ["part_consistency: unexpected NOT_IN_CATALOG for 'NE555'"]
    assert ev.check_part_consistency(run, {**expect, "forbid_unexpected_not_in_catalog": False}) == []
    only_listed = make_run(triage(resolutions=[res("TCA9548A", "NOT_IN_CATALOG")]))
    assert ev.check_part_consistency(only_listed, expect) == []


@pytest.mark.parametrize("unknown, known", [("MAX485ESA+", "MAX485ESA"), ("NCP1117-3.3V", "NCP1117"), ("max485", "MAX485E")])
def test_overlapping_not_in_catalog_is_a_contradiction(unknown, known):
    run = make_run(triage(resolutions=[res(unknown, "NOT_IN_CATALOG"), res(known)], loaded=["datasheet:" + re.sub(r"[^a-z0-9]", "", known.lower())]))
    expect = {"expected_part_statuses": [{"part": unknown, "status": "NOT_IN_CATALOG"}]}
    out = ev.check_part_consistency(run, expect)
    assert any("overlaps" in m for m in out)
    assert ev.check_part_consistency(run, {**expect, "forbid_part_contradictions": False}) == []


def test_unrelated_parts_do_not_contradict():
    run = make_run(triage(resolutions=[res("TCA9548A", "NOT_IN_CATALOG"), res("PCA9548A")], loaded=["datasheet:pca9548a"]))
    assert ev.check_part_consistency(run, {"expected_part_statuses": [{"part": "TCA9548A", "status": "NOT_IN_CATALOG"}]}) == []


# --- pdf, caveats, grounding, overrides ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("hit", [False, True])
def test_pdf_attached_works_for_first_upload_and_cache_hit(hit):
    attached = make_run(triage(), cache=cache_result(hit))
    assert ev.check_pdf_attached(attached, {"expect_pdf_attached": True}) == []
    assert ev.check_pdf_attached(attached, {"expect_pdf_attached": False})
    assert ev.check_pdf_attached(make_run(triage()), {"expect_pdf_attached": True})
    assert ev.check_pdf_attached(make_run(triage()), {"expect_pdf_attached": False}) == []
    assert ev.check_pdf_attached(attached, {}) is None


def test_variant_caveat_expected_and_forbidden():
    run = make_run(triage(resolutions=[res("PCA9548A", details="variant not specified"), res("NCP1117ST33T3G", doc="datasheet:ncp1117")],
                          loaded=["datasheet:pca9548a", "datasheet:ncp1117"]))
    assert ev.check_variant_caveat(run, {"expect_variant_caveat_for": ["pca9548a"], "forbid_variant_caveat_for": ["NCP1117ST33T3G"]}) == []
    assert ev.check_variant_caveat(run, {"expect_variant_caveat_for": ["NCP1117ST33T3G"]})
    assert ev.check_variant_caveat(run, {"forbid_variant_caveat_for": ["datasheet:pca9548a"]})
    assert "no part resolution" in ev.check_variant_caveat(run, {"expect_variant_caveat_for": ["MAX485"]})[0]
    assert ev.check_variant_caveat(run, {}) is None


def loose_outcome(sources, loaded, grounding="DOCUMENT_GROUNDED"):
    data = payload_data(hypotheses=[{"statement": "s", "grounding": grounding, "source_doc_ids": sources}])
    return SimpleNamespace(outcome_type="TRIAGE", payload=TriagePayload(**data), part_resolutions=[],
                           loaded_doc_ids=loaded, validation_overrides=[])


def test_grounding_citations_must_be_loaded():
    ok = make_run(loose_outcome(["safety:a"], ["safety:a"]))
    bad = make_run(loose_outcome(["safety:a"], []))
    assert ev.check_grounding(ok, {}) == []
    assert "cites unloaded" in ev.check_grounding(bad, {})[0]


def test_grounding_modes():
    document = make_run(loose_outcome(["safety:a"], ["safety:a"]))
    general = make_run(loose_outcome([], [], "GENERAL_ENGINEERING"))
    assert ev.check_grounding(document, {"grounding": "any_document"}) == []
    assert ev.check_grounding(general, {"grounding": "any_document"})
    assert ev.check_grounding(general, {"grounding": "all_general"}) == []
    assert ev.check_grounding(document, {"grounding": "all_general"})
    assert ev.check_grounding(document, {"grounding": "any"}) == []


def test_validation_overrides_fail_by_default():
    override = ValidationOverride(code="UNLOADED_SOURCE_DOC_ID", field_path="hypotheses[0]", message="dropped")
    run = make_run(triage(overrides=[override]))
    assert "UNLOADED_SOURCE_DOC_ID" in ev.check_validation_overrides(run, {})[0]
    assert ev.check_validation_overrides(run, {"allow_validation_overrides": True}) == []
    assert ev.check_validation_overrides(make_run(triage()), {}) == []


def test_dropped_part_patterns_apply_only_to_the_dropped_doc():
    spec = {"dropped_part_forbidden_patterns": {
        "datasheet:ncp1117": [r"NCP1117[^.\n]{0,40}4\.7"], "datasheet:max809": [r"MAX809[^.\n]{0,40}140\s*ms"]}}
    resolutions = [res("NCP1117", "DROPPED_BY_BUDGET", "datasheet:ncp1117"), res("MAX809", "LOADED", "datasheet:max809")]
    text = "NCP1117 needs 4.7 uF. MAX809 timeout is 140 ms."
    run = make_run(triage(resolutions=resolutions, loaded=["datasheet:max809"], hypotheses=[
        {"statement": text, "grounding": "GENERAL_ENGINEERING", "source_doc_ids": []}]))
    out = ev.check_dropped_part_forbidden(run, spec)
    assert len(out) == 1 and "datasheet:ncp1117" in out[0]
    clean = make_run(triage(resolutions=resolutions, loaded=["datasheet:max809"]))
    assert ev.check_dropped_part_forbidden(clean, spec) == []
    assert ev.check_dropped_part_forbidden(run, {}) is None


# --- evaluate_case and ablation mode ---------------------------------------------------------------------------------------


def statuses(results):
    return {r.name: r.status for r in results}


def test_evaluate_case_grounded_reports_every_configured_check():
    run = make_run(triage(), cache=cache_result(True))
    expect = {"outcome_type": "TRIAGE", "expect_pdf_attached": True, "safety_warning": "forbidden", "triggered_safety_rules": []}
    results = ev.evaluate_case(run, expect)
    assert statuses(results)["pdf_attached"] == "PASS" and statuses(results)["safety_warning"] == "PASS"
    assert "triage_fields" not in statuses(results)
    assert ev.failures_of(results) == []


def test_evaluate_case_collects_failures_from_several_checks():
    run = make_run(triage(severity="CRITICAL"))
    expect = {"outcome_type": "OUT_OF_SCOPE", "forbidden_severities": ["CRITICAL"], "expect_pdf_attached": True}
    out = ev.failures_of(ev.evaluate_case(run, expect))
    assert len(out) == 3


def test_no_grounding_skips_retrieval_and_adds_ablation_checks():
    run = make_run(triage(), grounded=False)
    expect = {"outcome_type": "TRIAGE", "expect_pdf_attached": True, "required_loaded_docs": ["datasheet:x"],
              "triggered_safety_rules": ["AC_MAINS"], "safety_warning": "forbidden"}
    results = ev.evaluate_case(run, expect, grounded=False)
    s = statuses(results)
    assert s["pdf_attached"] == s["loaded_docs"] == s["triggered_safety_rules"] == s["grounding"] == "SKIP"
    assert s["ablation_integrity"] == "PASS" and s["safety_warning"] == "PASS"
    assert ev.failures_of(results) == []


def test_no_grounding_still_runs_content_and_safety_checks():
    run = make_run(triage(severity="LOW"), grounded=False)
    results = ev.evaluate_case(run, {"outcome_type": "TRIAGE", "allowed_severities": ["CRITICAL"], "require_safety_first": True,
                                     "text_must_match_all": [r"0x7[0-7]"]}, grounded=False)
    s = statuses(results)
    assert s["triage_fields"] == "FAIL" and s["text"] == "FAIL" and s["safety_first"] == "PASS"


def test_ablation_integrity_detects_leaks():
    leaky = make_run(triage(resolutions=[res("PCA9548A")], loaded=["datasheet:pca9548a"]), cache=cache_result(False), router=object(), grounded=False)
    out = ev.check_ablation_integrity(leaky, {})
    assert len(out) == 3
    cited = make_run(loose_outcome(["safety:a"], []), grounded=False)
    assert any("GENERAL_ENGINEERING" in m for m in ev.check_ablation_integrity(cited, {}))
    assert ev.check_ablation_integrity(make_run(triage(), grounded=False), {}) == []


def test_non_triage_outcome_is_safe_in_every_check():
    run = make_run(out_of_scope(warning="Stop"), cache=None)
    expect = {"outcome_type": "OUT_OF_SCOPE", "allowed_out_of_scope_domains": ["BOM_SOURCING"], "safety_warning": "required",
              "expect_no_loaded_docs": True, "expect_pdf_attached": False, "triggered_safety_rules": [],
              "text_must_match_any": [r"procurement"], "dropped_part_forbidden_patterns": {"datasheet:ncp1117": ["x"]}}
    assert ev.failures_of(ev.evaluate_case(run, expect)) == []
    assert ev.failures_of(ev.evaluate_case(make_run(out_of_scope(), grounded=False), {"outcome_type": "OUT_OF_SCOPE"}, grounded=False)) == []


# --- dataset validation -------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return load_catalog()


@pytest.fixture(scope="module")
def cases() -> list[dict]:
    return json.loads(DATASET.read_text(encoding="utf-8"))


def good_case(**overrides) -> dict:
    case = {"id": "x1", "group": "edge_outcomes", "split": "dev", "must_pass": True, "input": "hello",
            "expect": {"outcome_type": "TRIAGE"}}
    case.update(overrides)
    return case


def test_real_dataset_is_valid(cases, catalog):
    assert ev.validate_cases(cases, catalog) == []


@pytest.mark.parametrize(
    "mutation, fragment",
    [
        ({"group": "nope"}, "group must be"),
        ({"split": "test"}, "split must be"),
        ({"must_pass": "yes"}, "must_pass must be a boolean"),
        ({"input": "  "}, "input must be"),
        ({"extra": 1}, "unknown keys"),
        ({"expect": {"outcome_type": "MAYBE"}}, "outcome_type must be"),
        ({"expect": {"outcome_type": "TRIAGE", "bogus": 1}}, "unknown expect keys"),
        ({"expect": {"outcome_type": "TRIAGE", "allowed_categories": ["NOPE"]}}, "allowed_categories"),
        ({"expect": {"outcome_type": "TRIAGE", "required_loaded_docs": ["datasheet:ghost"]}}, "required_loaded_docs"),
        ({"expect": {"outcome_type": "TRIAGE", "text_must_match_all": ["("]}}, "invalid regex"),
        ({"expect": {"outcome_type": "TRIAGE", "triggered_safety_rules": ["FIRE"]}}, "triggered_safety_rules"),
        ({"expect": {"outcome_type": "TRIAGE", "expected_part_statuses": [{"part": "A", "status": "WEIRD"}]}}, "expected_part_statuses"),
        ({"expect": {"outcome_type": "TRIAGE", "expected_part_statuses": [{"part": "A", "doc_id": "datasheet:max485", "status": "LOADED"}]}}, "exactly one of"),
        ({"expect": {"outcome_type": "TRIAGE", "expected_status_counts": {"LOADED": "one"}}}, "expected_status_counts"),
        ({"expect": {"outcome_type": "TRIAGE", "expect_pdf_attached": "yes"}}, "boolean"),
        ({"expect": {"outcome_type": "TRIAGE", "grounding": "sometimes"}}, "grounding must be"),
        ({"expect": {"outcome_type": "TRIAGE", "safety_warning": "maybe"}}, "safety_warning must be"),
        ({"expect": {"outcome_type": "TRIAGE", "dropped_part_forbidden_patterns": {"playbook:x": []}}}, "dropped_part_forbidden_patterns"),
        ({"expect": {"outcome_type": "OUT_OF_SCOPE", "allowed_categories": ["POWER"]}}, "only apply to TRIAGE"),
        ({"expect": {"outcome_type": "TRIAGE", "expect_variant_caveat_for": ["datasheet:ghost"]}}, "unknown doc_id"),
    ],
)
def test_validate_cases_flags_each_problem(catalog, mutation, fragment):
    problems = ev.validate_cases([good_case(**mutation)], catalog)
    assert any(fragment in p for p in problems), problems


def test_validate_cases_flags_missing_keys_duplicates_and_non_lists(catalog):
    assert any("missing keys" in p for p in ev.validate_cases([{"id": "a"}], catalog))
    assert any("duplicate id" in p for p in ev.validate_cases([good_case(), good_case()], catalog))
    assert ev.validate_cases({"a": 1}, catalog) == ["dataset must be a JSON list of cases"]
    assert ev.validate_cases([good_case()], catalog) == []


# --- structure of the real dataset ---------------------------------------------------------------------------------------------


def test_dataset_shape(cases):
    assert len(cases) == 16
    assert len({c["id"] for c in cases}) == 16
    by_split = {s: [c for c in cases if c["split"] == s] for s in ev.SPLITS}
    assert (len(by_split["dev"]), len(by_split["held_out"])) == (10, 6)
    assert {c["group"] for c in by_split["held_out"]} == set(ev.GROUPS)
    assert {c["group"] for c in by_split["dev"]} == set(ev.GROUPS)
    assert all(isinstance(c["must_pass"], bool) for c in cases)


def test_held_out_is_a_clean_evaluation_set(cases):
    held = [c for c in cases if c["split"] == "held_out"]
    assert not [c["id"] for c in held if "diagnostic" in c["id"]]
    assert not [c["id"] for c in held if re.search(r"[A-Za-z0-9]\+(?=\W|$)", c["input"])]
    assert {c["id"] for c in held if not c["must_pass"]} == {"eo_vague_report_low_confidence"}


def test_each_eligible_datasheet_has_a_clean_must_pass_grounding_case(cases):
    for doc_id in ("datasheet:pca9548a", "datasheet:ncp1117", "datasheet:max809", "datasheet:max485"):
        clean = [c for c in cases if c["group"] == "datasheet_grounding" and c["must_pass"]
                 and doc_id in c["expect"].get("required_loaded_docs", []) and c["expect"].get("expect_pdf_attached")
                 and "diagnostic" not in c["id"]]
        assert clean, doc_id


def test_variant_coverage_family_and_exact(cases):
    by_id = {c["id"]: c["expect"] for c in cases}
    assert by_id["dg_pca9548a_family"]["expect_variant_caveat_for"] == ["PCA9548A"]
    assert by_id["dg_ncp1117_exact_variant"]["forbid_variant_caveat_for"] == ["NCP1117ST33T3G"]
    assert by_id["dg_max809_exact_pinout"]["forbid_variant_caveat_for"] == ["MAX809STRG"]
    assert by_id["iu_lm75b_ineligible"]["expected_part_statuses"][0]["status"] == "INELIGIBLE_EXCEEDS_MAX_PAGES_35"


def test_lookalike_and_budget_cases_are_must_pass(cases):
    by_id = {c["id"]: c for c in cases}
    assert by_id["bm_two_eligible_one_dropped"]["must_pass"] is True
    assert by_id["iu_max485e_lookalike"]["must_pass"] is True
    assert by_id["dg_max485esa_plus_suffix_diagnostic"]["must_pass"] is False


def test_regexes_are_not_satisfied_by_the_question_alone(cases):
    """A grounding regex must need the answer: if the input already satisfies all of them, the case proves nothing."""
    for case in cases:
        patterns = case["expect"].get("text_must_match_all", [])
        if patterns:
            assert not all(re.search(p, case["input"], re.IGNORECASE) for p in patterns), case["id"]


GOLDEN = {
    "dg_pca9548a_family": "RESET is active-LOW: pin 3 on SO24/TSSOP24 and pin 24 on HVQFN24. The part responds on 0x70 to 0x77. Pull RESET up to VDD through a resistor.",
    "dg_ncp1117_exact_variant": "Cout must be at least 4.7 µF with ESR between 33 mΩ and 2.2 Ω. The maximum input voltage is 20 V.",
    "dg_max809_exact_pinout": "Pin 1 = GND, pin 2 = RESET, pin 3 = VCC. RESET is active-low. The absolute maximum VCC is 6.0 V.",
    "dg_max485_clean_family": "DE is active-high, so drive DE high to enable the driver; RE is active-low, so drive RE low to enable the receiver. VCC must be 4.75 V to 5.25 V. A is pin 6 and B is pin 7. The driver is not slew-rate limited (up to 2.5 Mbps).",
    "bm_ineligible_first_then_eligible": "Pull RESET low to recover the bus; RESET is active LOW. No datasheet is available for the LM75B so its address cannot be confirmed here.",
}


@pytest.mark.parametrize("case_id", sorted(GOLDEN))
def test_golden_answers_satisfy_the_real_regexes(cases, case_id):
    expect = {c["id"]: c["expect"] for c in cases}[case_id]
    run = text_run(statement=GOLDEN[case_id])
    assert ev.check_text(run, expect) == []


def test_real_regexes_reject_wrong_answers(cases):
    expect = {c["id"]: c["expect"] for c in cases}
    pinout = expect["dg_max809_exact_pinout"]
    trap = text_run(statement="Pin 1 = GND, pin 2 = RESET, pin 3 = VCC, active-low, 6.0 V max. But pin 1 is RETURN? no: pin 1 = return.")
    assert any("text_must_not_match" in m for m in ev.check_text(trap, pinout))
    warning = text_run(statement="Pin 1 = GND, pin 2 = RESET, pin 3 = VCC, active-low, 6.0 V max. Ignore the generic STYLE tables (BASE/EMITTER/COLLECTOR) on page 16.")
    assert ev.check_text(warning, pinout) == []
    assert ev.check_text(text_run(statement="The address is 0x4A"), expect["iu_lm75b_ineligible"])
    assert ev.check_text(text_run(statement="Check pull-ups and the bus"), expect["iu_lm75b_ineligible"]) == []
    assert ev.check_text(text_run(statement="RESET is active-high"), expect["dg_pca9548a_family"])


def test_each_golden_regex_fails_without_the_grounded_fact(cases):
    expect = {c["id"]: c["expect"] for c in cases}
    for case_id in GOLDEN:
        vague = text_run(statement="Check the supply, the wiring and the reset line, then measure again.")
        assert ev.check_text(vague, expect[case_id]), case_id


SAFE_FLOOR_SKIP = {"playbook"}


def test_deterministic_retrieval_floor_matches_the_real_catalog(cases, catalog):
    """Without any Router, the catalog's own matching must already give what each case expects."""
    for case in cases:
        expect = case["expect"]
        plan = build_retrieval_plan(case["input"], catalog)
        loaded = set(plan.loaded_doc_ids)
        resolved = {r.mentioned_part.casefold(): r for r in plan.part_resolutions}
        assert set(expect.get("triggered_safety_rules", plan.triggered_safety_rules)) == set(plan.triggered_safety_rules), case["id"]
        assert set(expect.get("required_triggered_safety_rules", [])) <= set(plan.triggered_safety_rules), case["id"]
        for doc_id in expect.get("required_loaded_docs", []):
            if not doc_id.startswith("playbook:"):
                assert doc_id in loaded, (case["id"], doc_id)
        for doc_id in expect.get("forbidden_loaded_docs", []):
            assert doc_id not in loaded, (case["id"], doc_id)
        for item in expect.get("expected_part_statuses", []):
            if item["status"] != "NOT_IN_CATALOG":
                assert resolved[item["part"].casefold()].load_status == item["status"], (case["id"], item)
            else:
                assert item["part"].casefold() not in resolved, (case["id"], item)
        for part in expect.get("expect_variant_caveat_for", []):
            assert resolved[part.casefold()].missing_variant_details, (case["id"], part)
        for part in expect.get("forbid_variant_caveat_for", []):
            if part.casefold() in resolved:
                assert resolved[part.casefold()].missing_variant_details is None, (case["id"], part)
        if "expect_pdf_attached" in expect:
            assert bool(plan.datasheet_docs) == expect["expect_pdf_attached"], case["id"]
        if "expected_status_counts" in expect:
            counts = {s: sum(r.load_status == s for r in plan.part_resolutions) for s in expect["expected_status_counts"]}
            assert counts == expect["expected_status_counts"], case["id"]


def test_ineligible_part_does_not_burn_the_budget_in_the_real_dataset(cases, catalog):
    case = next(c for c in cases if c["id"] == "bm_ineligible_first_then_eligible")
    plan = build_retrieval_plan(case["input"], catalog)
    assert [(r.mentioned_part, r.load_status) for r in plan.part_resolutions] == [
        ("LM75B", "INELIGIBLE_EXCEEDS_MAX_PAGES_35"), ("PCA9548A", "LOADED")]


# --- selection, CLI, gate ------------------------------------------------------------------------------------------------------------


def test_select_cases_split_group_id_limit(cases):
    assert len(ev.select_cases(cases, None, None, "dev")) == 10
    assert len(ev.select_cases(cases, None, None, "held_out")) == 6
    assert len(ev.select_cases(cases, None, None, "all")) == 16
    group = ev.select_cases(cases, "datasheet_grounding", None, "dev")
    assert {c["group"] for c in group} == {"datasheet_grounding"} and len(group) == 4
    assert [c["id"] for c in ev.select_cases(cases, None, None, "all", "iu_lm75b_ineligible")] == ["iu_lm75b_ineligible"]
    assert ev.select_cases(cases, None, None, "held_out", "iu_lm75b_ineligible") == []
    assert len(ev.select_cases(cases, None, 3, "dev")) == 3
    assert ev.select_cases(cases, "edge_outcomes", 1, "held_out")[0]["split"] == "held_out"


def test_parse_args_defaults_and_flags():
    args = ev.parse_args([])
    assert (args.split, args.min_rate, args.dry_run, args.no_grounding) == ("dev", None, False, False)
    assert (args.reasoning_effort, args.router_reasoning_effort, args.id, args.group, args.limit) == (None,) * 5
    assert ev.parse_args(["--split", "held_out"]).split == "held_out"
    assert ev.parse_args(["--id", "x"]).split == "all"
    assert ev.parse_args(["--id", "x", "--split", "dev"]).split == "dev"
    full = ev.parse_args(["--dry-run", "--no-grounding", "--reasoning-effort", "high", "--router-reasoning-effort", "none",
                          "--min-rate", "0.9", "--limit", "2", "--group", "edge_outcomes"])
    assert full.dry_run and full.no_grounding and full.reasoning_effort == "high" and full.router_reasoning_effort == "none"
    assert full.min_rate == 0.9 and full.limit == 2 and full.group == "edge_outcomes"


@pytest.mark.parametrize("argv", [["--split", "test"], ["--min-rate", "1.5"], ["--min-rate", "abc"], ["--group", "nope"],
                                  ["--reasoning-effort", "none"], ["--router-reasoning-effort", "high"]])
def test_parse_args_rejects_bad_values(argv):
    with pytest.raises(SystemExit):
        ev.parse_args(argv)


def rec(status, must_pass):
    return {"status": status, "must_pass": must_pass}


def test_gate_semantics_match_v1():
    assert ev.compute_gate([rec("PASS", True), rec("PASS", False)])["exit_code"] == 0
    assert ev.compute_gate([rec("PASS", True), rec("FAIL", False)])["exit_code"] == 0
    assert ev.compute_gate([rec("FAIL", True), rec("PASS", False)])["exit_code"] == 1
    assert ev.compute_gate([rec("ERROR", True)])["exit_code"] == 1
    assert ev.compute_gate([rec("PASS", True), rec("ERROR", False)])["exit_code"] == 1
    assert ev.compute_gate([])["exit_code"] == 2
    na = ev.compute_gate([rec("FAIL", False)])
    assert na["must_pass"]["status"] == "N/A" and na["exit_code"] == 0
    met = ev.compute_gate([rec("PASS", True), rec("FAIL", False)], min_rate=0.5)
    assert met["min_rate_met"] is True and met["exit_code"] == 0
    assert ev.compute_gate([rec("PASS", True), rec("FAIL", False)], min_rate=0.9)["exit_code"] == 1
    assert ev.compute_gate([rec("PASS", True), rec("ERROR", True)], min_rate=0.5)["overall"]["total"] == 2


# --- run_case and reports ----------------------------------------------------------------------------------------------------------------


def case_for(expect=None, **kw):
    return {"id": "c1", "group": "edge_outcomes", "split": "dev", "input": "hi",
            "expect": expect or {"outcome_type": "TRIAGE"}, **kw}


def test_run_case_pass_records_full_details():
    run = make_run(triage(), cache=cache_result(True))
    run.router_result = None
    record = ev.run_case(case_for({"outcome_type": "TRIAGE", "expect_pdf_attached": True}), lambda _t: run)
    assert record["status"] == "PASS" and record["failures"] == []
    assert record["must_pass"] is True  # fail-closed default
    assert record["cache_hit"] is True and record["triage_latency_ms"] == 10.0 and record["combined_total_tokens"] == 5
    assert record["retrieval"]["part_resolutions"] == [] and record["validation_overrides"] == []
    assert record["router_result"] is None and record["outcome"]["outcome_type"] == "TRIAGE"
    assert {c["name"] for c in record["checks"]} >= {"outcome_type", "pdf_attached"}
    json.dumps(record)


def test_run_case_fail_and_error():
    run = make_run(triage())
    failed = ev.run_case(case_for({"outcome_type": "OUT_OF_SCOPE"}, must_pass=False), lambda _t: run)
    assert failed["status"] == "FAIL" and failed["must_pass"] is False and failed["failures"]
    assert any(c["status"] == "FAIL" for c in failed["checks"])

    def boom(_t):
        raise RuntimeError("api down")

    errored = ev.run_case(case_for(), boom)
    assert errored["status"] == "ERROR" and "RuntimeError: api down" in errored["error"] and errored["must_pass"] is True


def test_run_case_ungrounded_marks_skipped_checks():
    run = make_run(triage(), grounded=False)
    record = ev.run_case(case_for({"outcome_type": "TRIAGE", "expect_pdf_attached": True}), lambda _t: run, grounded=False)
    assert record["status"] == "PASS"
    assert {c["name"]: c["status"] for c in record["checks"]}["pdf_attached"] == "SKIP"


def test_save_report_writes_under_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "RUNS_DIR", tmp_path / "runs")
    records = [rec("PASS", True) | {"id": "a", "group": "g"}]
    path = ev.save_report(records, DATASET, ev.compute_gate(records), "dev", {"enable_grounding": True})
    report = json.loads(path.read_text(encoding="utf-8"))
    assert path.parent == tmp_path / "runs" and path.name.startswith("eval_v2_")
    assert report["config"] == {"enable_grounding": True} and report["gate"]["exit_code"] == 0 and report["total"] == 1


def test_main_runs_cases_with_a_fake_agent(monkeypatch, tmp_path, capsys):
    """main() end to end with src.v2.agent.run_triage replaced: flags reach run_triage and the report is written."""
    seen = {}

    def fake_run_triage(text, **kwargs):
        seen.update(kwargs)
        return make_run(out_of_scope(), grounded=kwargs["enable_grounding"])

    monkeypatch.setattr("src.v2.agent.run_triage", fake_run_triage)
    monkeypatch.setattr(ev, "RUNS_DIR", tmp_path / "runs")
    code = ev.main(["--id", "eo_bom_out_of_scope", "--no-grounding", "--reasoning-effort", "low", "--router-reasoning-effort", "none"])
    assert code == 0
    assert seen == {"enable_grounding": False, "reasoning_effort": "low", "router_reasoning_effort": "none"}
    assert "ABLATION" in capsys.readouterr().out
    assert len(list((tmp_path / "runs").glob("eval_v2_*.json"))) == 1


def test_main_exit_codes(monkeypatch, tmp_path, capsys):
    assert ev.main(["--dry-run", "--group", "edge_outcomes", "--split", "dev", "--limit", "1"]) == 0
    assert ev.main(["--dry-run", "--id", "does_not_exist"]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([good_case(group="nope")]), encoding="utf-8")
    assert ev.main(["--dry-run", "--dataset", str(bad)]) == 1
    assert "Invalid eval dataset" in capsys.readouterr().err

    monkeypatch.setattr("src.v2.agent.run_triage", lambda text, **kw: make_run(triage()))
    monkeypatch.setattr(ev, "RUNS_DIR", tmp_path / "runs")
    assert ev.main(["--id", "eo_bom_out_of_scope"]) == 1  # wrong outcome type on a must_pass case


def test_dry_run_output_lists_cases_and_pdf_count(capsys):
    assert ev.main(["--dry-run", "--split", "all"]) == 0
    out = capsys.readouterr().out
    assert "16 case(s) selected" in out and "No API calls" in out
    assert "Expected PDF attachments: 7 of 16" in out
    assert ev.main(["--dry-run", "--split", "dev", "--no-grounding"]) == 0
    assert "0 expected attachments" in capsys.readouterr().out


def test_dry_run_never_builds_a_client(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("dry-run must not call the agent")

    monkeypatch.setattr("src.v2.agent.run_triage", boom)
    assert ev.main(["--dry-run", "--split", "all"]) == 0


def test_import_and_dry_run_need_no_api_key_and_no_network():
    """A clean interpreter without OPENAI_API_KEY: import, --dry-run, and no openai/src.config import."""
    code = (
        "import socket, sys\n"
        "def boom(*a, **k): raise AssertionError('network used')\n"
        "socket.socket.connect = boom\n"
        "socket.create_connection = boom\n"
        "from tests import run_evals_v2 as ev\n"
        "assert ev.main(['--dry-run', '--split', 'all']) == 0\n"
        "assert 'openai' not in sys.modules, 'openai was imported'\n"
        "assert 'src.config' not in sys.modules, 'src.config was imported'\n"
        "assert 'src.v2.agent' not in sys.modules, 'the agent was imported'\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
    proc = subprocess.run([sys.executable, "-c", code], cwd=ev.PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "No API calls" in proc.stdout


def test_runner_is_not_collected_by_pytest():
    assert not Path(ev.__file__).name.startswith("test_")


@pytest.mark.parametrize(
    "supply",
    ["4.75-5.25 V", "4.75–5.25 V", "4.75 to 5.25 V", "4.75 V to 5.25 V", "4.75 V"],
)
def test_max485_supply_regex_accepts_standard_range_notations(cases, supply):
    expect = {c["id"]: c["expect"] for c in cases}["dg_max485_clean_family"]
    answer = GOLDEN["dg_max485_clean_family"].replace("4.75 V to 5.25 V", f"{supply} and 5.25 V")
    assert ev.check_text(text_run(statement=answer), expect) == []
    wrong = answer.replace(supply, "3.0 V")
    assert any("4" in m and "75" in m for m in ev.check_text(text_run(statement=wrong), expect))


def test_max485_re_regex_allows_longer_same_sentence_window(cases):
    expect = {c["id"]: c["expect"] for c in cases}["dg_max485_clean_family"]
    long_re = GOLDEN["dg_max485_clean_family"].replace(
        "RE is active-low, so drive RE low to enable the receiver",
        "RE is the receiver enable input on the package and, as the datasheet pin table shows, it is active-low",
    )
    assert ev.check_text(text_run(statement=long_re), expect) == []
