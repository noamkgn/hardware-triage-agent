"""Offline tests for src/v3/case_state.py (no API, no network)."""

import pytest
from pydantic import ValidationError

from src.v2.schemas import OutOfScopeResult, TriageResult
from src.v3.case_state import (
    CaseClosedError,
    CaseState,
    CatalogDatasheetRef,
    TurnRecord,
    start_case,
    status_for,
)
from tests.v3_support import out_of_scope_payload, triage_payload


def record(n: int, *, oos: bool = False, combined: int | None = 100, latency: float = 10.0) -> TurnRecord:
    outcome = (
        OutOfScopeResult(payload=out_of_scope_payload()) if oos else TriageResult(payload=triage_payload())
    )
    return TurnRecord(
        turn_number=n, user_message=f"message {n}", outcome=outcome, router_selected_doc_ids=[],
        router_mentioned_parts=[], loaded_doc_ids=[], attachment=None, datasheet_decision="NONE",
        triggered_safety_rules=[], file_id=None, file_refresh_retried=False, model="m",
        reasoning_effort="medium", router_model="r", input_tokens=None, output_tokens=None,
        total_tokens=None, router_total_tokens=None, combined_total_tokens=combined, cached_tokens=None,
        triage_latency_ms=5.0, total_latency_ms=latency,
    )


def state_with(turns, max_turns=5, **kw) -> CaseState:
    return CaseState(case_id="c1", max_turns=max_turns, status=status_for(turns, max_turns), turns=turns, **kw)


def test_start_case_defaults_and_random_ids():
    a, b = start_case(), start_case()
    assert a.status == "OPEN" and a.max_turns == 5 and a.turn_count == 0 and a.turns == []
    assert a.case_id != b.case_id
    assert start_case("my-case").case_id == "my-case"
    with pytest.raises(ValidationError):
        start_case("   ")


def test_state_is_frozen():
    state = start_case("c")
    with pytest.raises(ValidationError):
        state.status = "CLOSED_MAX_TURNS"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        CaseState.model_validate({**state.model_dump(), "unknown": 1})


def test_status_rules():
    assert status_for([], 5) == "OPEN"
    assert status_for([record(1)], 5) == "OPEN"
    assert status_for([record(1, oos=True)], 5) == "CLOSED_OUT_OF_SCOPE"
    # Out of scope on turn 2+ is recorded but does not close the case.
    assert status_for([record(1), record(2, oos=True)], 5) == "OPEN"
    assert status_for([record(i) for i in range(1, 6)], 5) == "CLOSED_MAX_TURNS"
    # Turn 5 out of scope closes by max turns, not by scope.
    assert status_for([*(record(i) for i in range(1, 5)), record(5, oos=True)], 5) == "CLOSED_MAX_TURNS"


def test_validator_rejects_inconsistent_state():
    with pytest.raises(ValidationError, match="status is OPEN"):
        CaseState(case_id="c", turns=[record(1, oos=True)], status="OPEN")
    with pytest.raises(ValidationError, match="1..n"):
        CaseState(case_id="c", turns=[record(2)], status="OPEN")
    with pytest.raises(ValidationError, match="exceed max_turns"):
        CaseState(case_id="c", max_turns=1, turns=[record(1), record(2)], status="CLOSED_MAX_TURNS")


def test_aggregates_sum_router_plus_triage_tokens_and_latency():
    state = state_with([record(1, combined=1500, latency=100.0), record(2, combined=None), record(3, combined=700, latency=50.5)])
    assert state.turn_count == 3
    assert state.total_tokens == 2200  # combined_total_tokens, unknown counts skipped
    assert state.total_latency_ms == pytest.approx(160.5)
    assert start_case().total_tokens == 0


def test_json_round_trip_preserves_everything():
    state = state_with([record(1), record(2, oos=True)], active_attachment=CatalogDatasheetRef(doc_id="datasheet:chip"),
                       sticky_safety_doc_ids=["safety:smoke"], cumulative_triggered_rules=["BURNING_OR_SMOKE"])
    restored = CaseState.model_validate_json(state.model_dump_json())
    assert restored == state
    assert restored.turns[1].outcome.outcome_type == "OUT_OF_SCOPE"
    assert restored.total_tokens == state.total_tokens


def test_closed_error_carries_status():
    error = CaseClosedError("CLOSED_MAX_TURNS")
    assert error.status == "CLOSED_MAX_TURNS" and "closed" in str(error)
