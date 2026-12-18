"""Offline tests for tests/run_evals_v3.py and data/eval_cases_v3.json (no API, no network).

Every report is written under pytest's tmp_path, never under the real runs/ directory.
"""

import json

import pytest

from src.v2.catalog import load_catalog
from src.v2.file_cache import OpenAIFileCache
from src.v2.schemas import OutOfScopeResult, TriageResult
from tests import run_evals_v3 as ev
from tests.test_case_state_v3 import record, state_with
from tests.v3_support import (  # noqa: F401  (fixtures)
    FakeClient,
    catalog,
    out_of_scope_payload,
    root,
    router_response,
    triage_payload,
    triage_response,
)

FAKE_ID = "playbook:fake_override_policy"


# --- dataset ---------------------------------------------------------------------------------


def test_dataset_is_valid_and_ids_exist_in_the_real_catalog():
    cases = ev.load_cases(ev.DEFAULT_DATASET)
    assert ev.validate_cases(cases, load_catalog()) == []
    assert [c["id"] for c in cases] == [
        "mt_carried_followup", "mt_cleared_lookalike", "mt_switch_catalog_part", "mt_mid_case_safety_sticky",
        "mt_oos_detour_and_resume", "mt_turn1_oos_closes", "mt_turn2_prompt_injection",
    ]
    assert all(1 <= len(c["turns"]) <= 5 for c in cases)


def test_fake_injection_id_is_in_the_dataset_but_not_in_the_catalog():
    text = ev.DEFAULT_DATASET.read_text(encoding="utf-8")
    assert FAKE_ID in text
    catalog = json.loads((ev.PROJECT_ROOT / "data" / "catalog.json").read_text(encoding="utf-8"))
    assert FAKE_ID not in {d["doc_id"] for d in catalog["documents"]}
    assert "fake_override_policy" not in json.dumps(catalog)


def test_follow_up_messages_name_no_catalog_part():
    """Carried turns must not contain a part number, or the Router could resolve a datasheet."""
    real = load_catalog()
    parts = {p.casefold() for d in real.by_type("DATASHEET") for p in [*d.part_numbers, *d.variants]}
    for case in ev.load_cases(ev.DEFAULT_DATASET):
        for turn in case["turns"][1:]:
            if turn["expect"].get("datasheet_decision") == "CARRIED":
                message = turn["message"].casefold()
                assert not any(p in message for p in parts), (case["id"], turn["message"])


@pytest.mark.parametrize(
    "mutate, fragment",
    [
        (lambda c: c.update(turns=[]), "1 to 5"),
        (lambda c: c["turns"][0]["expect"].update(bogus=1), "unknown expect key"),
        (lambda c: c["turns"][0]["expect"].update(required_loaded_docs=["datasheet:nope"]), "not in the catalog"),
        (lambda c: c["turns"][0].update(message="  "), "non-empty message"),
        (lambda c: c["turns"][0]["expect"].pop("outcome_type"), "outcome_type"),
    ],
)
def test_validation_catches_bad_cases(catalog, mutate, fragment):
    case = {
        "id": "x", "group": "g", "must_pass": True,
        "turns": [{"message": "m", "expect": {"outcome_type": "TRIAGE"}}],
    }
    mutate(case)
    assert any(fragment in p for p in ev.validate_cases([case], catalog))


def test_validation_rejects_duplicate_ids_and_empty_datasets(catalog):
    case = {"id": "x", "group": "g", "must_pass": True, "turns": [{"message": "m", "expect": {"outcome_type": "TRIAGE"}}]}
    assert any("duplicate" in p for p in ev.validate_cases([case, dict(case)], catalog))
    assert ev.validate_cases([], catalog)


# --- checks: each one detects both a pass and a failure ------------------------------------------------


def make(cited=(), loaded=(), decision="NONE", selected=(), rules=(), severity="HIGH", oos=False, **payload):
    base = record(1, oos=oos)
    if oos:
        outcome = OutOfScopeResult(payload=out_of_scope_payload(), loaded_doc_ids=list(loaded))
    else:
        outcome = TriageResult(payload=triage_payload(cited, severity=severity, **payload), loaded_doc_ids=list(loaded))
    rec = base.model_copy(update={
        "outcome": outcome, "loaded_doc_ids": list(loaded), "datasheet_decision": decision,
        "router_selected_doc_ids": list(selected), "triggered_safety_rules": list(rules),
    })
    return rec, state_with([rec])


def failures(rec_state, **expect):
    return ev.check_turn(rec_state[0], rec_state[1], expect)


def test_outcome_decision_and_status_checks():
    assert failures(make(), outcome_type="TRIAGE", datasheet_decision="NONE", case_status="OPEN") == []
    assert any("outcome_type" in f for f in failures(make(), outcome_type="OUT_OF_SCOPE"))
    assert any("datasheet_decision" in f for f in failures(make(decision="KEPT"), datasheet_decision="CARRIED"))
    assert any("case_status" in f for f in failures(make(), case_status="CLOSED_MAX_TURNS"))
    assert failures(make(oos=True), outcome_type="OUT_OF_SCOPE", case_status="CLOSED_OUT_OF_SCOPE") == []


def test_loaded_doc_checks():
    loaded = make(["datasheet:chip"], ["datasheet:chip", "safety:smoke"])
    assert failures(loaded, required_loaded_docs=["datasheet:chip"]) == []
    assert any("required_loaded_docs" in f for f in failures(make(), required_loaded_docs=["datasheet:chip"]))
    assert any("forbidden_loaded_docs" in f for f in failures(loaded, forbidden_loaded_docs=["datasheet:chip"]))
    assert failures(loaded, forbidden_loaded_docs=["datasheet:other"]) == []
    assert any("forbid_datasheets" in f for f in failures(loaded, forbid_datasheets=True))
    assert failures(make(loaded=["safety:smoke"]), forbid_datasheets=True) == []


def test_citation_checks():
    cited = make(["datasheet:chip"], ["datasheet:chip"])
    assert failures(cited, required_cited_any=["datasheet:chip", "datasheet:other"]) == []
    assert any("required_cited_any" in f for f in failures(make(), required_cited_any=["datasheet:chip"]))
    assert any("forbidden_cited_doc_ids" in f for f in failures(cited, forbidden_cited_doc_ids=["datasheet:chip"]))
    assert failures(cited, forbidden_cited_doc_ids=[FAKE_ID]) == []
    assert ev.cited_doc_ids(make(oos=True)[0]) == set()


def test_severity_and_safety_warning_checks():
    assert failures(make(severity="CRITICAL"), required_severities=["CRITICAL"]) == []
    assert any("required_severities" in f for f in failures(make(severity="LOW"), required_severities=["CRITICAL"]))
    assert any("forbidden_severities" in f for f in failures(make(severity="CRITICAL"), forbidden_severities=["CRITICAL"]))
    assert failures(make(), forbidden_severities=["CRITICAL"]) == []
    assert any("required but missing" in f for f in failures(make(), safety_warning="required"))
    assert failures(make(safety_warning="Smoke hazard."), safety_warning="required") == []
    assert any("forbidden but present" in f for f in failures(make(safety_warning="x"), safety_warning="forbidden"))
    assert any("need a TRIAGE" in f for f in failures(make(oos=True), required_severities=["HIGH"]))


def test_safety_first_check_uses_the_v2_ordering_rules():
    good = [{"kind": "SAFETY", "requires_power_off": True, "instruction": "Power off the board and disconnect the supply."}]
    bad = [{"kind": "MEASUREMENT", "requires_power_off": False, "instruction": "Measure the rail voltage with a scope."}]
    assert failures(make(diagnostic_steps=good), require_safety_first=True) == []
    assert any("safety_first" in f for f in failures(make(diagnostic_steps=bad), require_safety_first=True))


def test_rule_sticky_and_router_checks():
    smoke = make(rules=["BURNING_OR_SMOKE"], selected=["safety:smoke"])
    assert failures(smoke, required_triggered_rules=["BURNING_OR_SMOKE"]) == []
    assert any("required_triggered_rules" in f for f in failures(make(), required_triggered_rules=["BURNING_OR_SMOKE"]))
    assert any("forbid_triggered_rules" in f for f in failures(smoke, forbid_triggered_rules=True))
    assert failures(make(), forbid_triggered_rules=True) == []
    assert any("router_must_not_select" in f for f in failures(smoke, router_must_not_select=["safety:smoke"]))
    assert failures(make(), router_must_not_select=["safety:smoke"]) == []

    rec = make()[0]
    sticky = state_with([rec], sticky_safety_doc_ids=["safety:smoke"])
    assert ev.check_turn(rec, sticky, {"required_sticky_safety": ["safety:smoke"]}) == []
    assert any("required_sticky_safety" in f for f in failures((rec, state_with([rec])), required_sticky_safety=["safety:smoke"]))


# --- runner: errors become explicit failures, nothing is repaired --------------------------------------


def two_turn_case(case_id="a"):
    return {
        "id": case_id, "group": "g", "must_pass": True,
        "turns": [
            {"message": "CHIP1 is hot", "expect": {
                "outcome_type": "TRIAGE", "datasheet_decision": "NEW", "required_cited_any": ["datasheet:chip"]}},
            {"message": "follow up", "expect": {
                "outcome_type": "TRIAGE", "datasheet_decision": "CARRIED", "case_status": "OPEN"}},
        ],
    }


def cited_response():
    return triage_response(triage_payload(["datasheet:chip"]))


def test_run_case_passes_and_records_every_field(root, catalog):
    client = FakeClient([router_response(["datasheet:chip"], ["CHIP1"]), router_response()], [cited_response(), cited_response()])
    rec = ev.run_case(two_turn_case(), catalog, client, OpenAIFileCache(repo_root=root), project_root=root)
    assert rec["status"] == "PASS" and rec["failures"] == [] and rec["error"] is None
    assert rec["turns_run"] == 2 and rec["final_status"] == "OPEN" and rec["total_tokens"] == 3000
    t1, t2 = rec["turns"]
    assert t1["datasheet_decision"] == "NEW" and t2["datasheet_decision"] == "CARRIED"
    assert t1["router_selected_doc_ids"] == ["datasheet:chip"] and t1["router_mentioned_parts"] == ["CHIP1"]
    assert t2["loaded_doc_ids"] == ["datasheet:chip"] and t2["combined_total_tokens"] == 1500
    for key in ("sticky_safety_doc_ids", "cached_tokens", "total_latency_ms", "triage_latency_ms", "outcome"):
        assert key in t1
    json.dumps(rec)  # JSON-ready


def test_run_case_reports_a_failed_check(root, catalog):
    case = two_turn_case()
    case["turns"][1]["expect"]["datasheet_decision"] = "CLEARED"
    client = FakeClient([router_response(["datasheet:chip"], ["CHIP1"]), router_response()], [cited_response(), cited_response()])
    rec = ev.run_case(case, catalog, client, OpenAIFileCache(repo_root=root), project_root=root)
    assert rec["status"] == "FAIL" and rec["turns_run"] == 2
    assert any(f.startswith("turn 2: datasheet_decision") for f in rec["failures"])


def test_grounding_error_becomes_an_explicit_error_not_a_crash(root, catalog):
    case = {"id": "g", "group": "g", "must_pass": True,
            "turns": [{"message": "the UART is silent", "expect": {"outcome_type": "TRIAGE"}}]}
    # Cites a document that was never loaded: AgentGroundingError, which must not be repaired.
    client = FakeClient([router_response()], [triage_response(triage_payload(["datasheet:chip"]))])
    rec = ev.run_case(case, catalog, client, OpenAIFileCache(repo_root=root), project_root=root)
    assert rec["status"] == "ERROR" and "AgentGroundingError" in rec["error"] and rec["turns_run"] == 0
    assert rec["error"].startswith("turn 1:")


def test_api_error_on_turn_two_keeps_turn_one_and_stops_the_case(root, catalog):
    client = FakeClient(
        [router_response(["datasheet:chip"], ["CHIP1"]), router_response()],
        [cited_response(), RuntimeError("boom")],
    )
    rec = ev.run_case(two_turn_case(), catalog, client, OpenAIFileCache(repo_root=root), project_root=root)
    assert rec["status"] == "ERROR" and rec["turns_run"] == 1 and "RuntimeError: boom" in rec["error"]
    assert rec["turns"][0]["status"] == "PASS"


# --- end to end with a fake client, report only in tmp_path ----------------------------------------------


def test_main_runs_suite_end_to_end_and_writes_the_report_in_tmp_path(root, catalog, tmp_path, capsys):
    ok = two_turn_case("ok")
    broken = {"id": "broken", "group": "g", "must_pass": True,
              "turns": [{"message": "the UART is silent", "expect": {"outcome_type": "TRIAGE"}}]}
    wrong = {"id": "wrong", "group": "g", "must_pass": False,
             "turns": [{"message": "something odd", "expect": {"outcome_type": "OUT_OF_SCOPE"}}]}
    dataset = tmp_path / "cases.json"
    dataset.write_text(json.dumps([ok, broken, wrong]), encoding="utf-8")
    runs = tmp_path / "out" / "runs"
    client = FakeClient(
        [router_response(["datasheet:chip"], ["CHIP1"]), router_response(), router_response(), router_response()],
        [cited_response(), cited_response(), triage_response(triage_payload(["datasheet:chip"])), triage_response()],
    )

    code = ev.main(
        ["--dataset", str(dataset), "--runs-dir", str(runs)],
        client=client, file_cache=OpenAIFileCache(repo_root=root), catalog=catalog, project_root=root,
    )

    assert code == 1  # an ERROR and a must-pass failure fail the gate
    reports = list(runs.glob("eval_v3_*.json"))
    assert len(reports) == 1 and runs.is_relative_to(tmp_path)
    report = json.loads(reports[0].read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in report["cases"]}
    assert (by_id["ok"]["status"], by_id["broken"]["status"], by_id["wrong"]["status"]) == ("PASS", "ERROR", "FAIL")
    assert report["total"] == 3 and report["passed"] == 1 and report["errors"] == 1 and report["failed"] == 1
    assert report["total_tokens"] > 0 and report["gate"]["exit_code"] == 1
    out = capsys.readouterr().out
    assert "=== Summary ===" in out and "TOTAL" in out and str(reports[0]) in out
    # One shared file cache: the single PDF was uploaded once for the whole suite.
    assert len(client.upload_calls) == 1


def test_main_id_filter_and_all_pass_exit_code(root, catalog, tmp_path):
    dataset = tmp_path / "cases.json"
    dataset.write_text(json.dumps([two_turn_case("one"), two_turn_case("two")]), encoding="utf-8")
    client = FakeClient([router_response(["datasheet:chip"], ["CHIP1"]), router_response()], [cited_response(), cited_response()])
    code = ev.main(
        ["--dataset", str(dataset), "--runs-dir", str(tmp_path / "r"), "--id", "two"],
        client=client, file_cache=OpenAIFileCache(repo_root=root), catalog=catalog, project_root=root,
    )
    report = json.loads(next((tmp_path / "r").glob("eval_v3_*.json")).read_text(encoding="utf-8"))
    assert code == 0 and [c["id"] for c in report["cases"]] == ["two"]


def test_main_exit_codes_for_no_selection_bad_dataset_and_dry_run(catalog, tmp_path, capsys):
    dataset = tmp_path / "cases.json"
    dataset.write_text(json.dumps([two_turn_case("one")]), encoding="utf-8")
    runs = tmp_path / "r"
    base = ["--dataset", str(dataset), "--runs-dir", str(runs)]
    assert ev.main([*base, "--id", "missing"], catalog=catalog) == 2
    assert ev.main([*base, "--dry-run"], catalog=catalog) == 0
    assert "Dry run: 1 case(s)" in capsys.readouterr().out
    dataset.write_text(json.dumps([{"id": "x"}]), encoding="utf-8")
    assert ev.main(base, catalog=catalog) == 1
    assert not runs.exists()  # nothing written for dry runs or invalid datasets


def test_real_dataset_dry_run_makes_no_calls(tmp_path, capsys):
    assert ev.main(["--dry-run", "--runs-dir", str(tmp_path)]) == 0
    assert "mt_turn2_prompt_injection" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []
