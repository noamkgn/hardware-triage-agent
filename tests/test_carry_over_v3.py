"""Offline tests for src/v3/carry_over.py: the three datasheet carry-over states."""

import pytest

from src.v2.catalog import build_retrieval_plan
from src.v2.schemas import PartResolution
from src.v3.carry_over import active_resolution_for, decide_datasheet, merge_ordered
from src.v3.case_state import CaseState, CaseStateError, CatalogDatasheetRef
from tests.v3_support import catalog  # noqa: F401  (fixture)

RES_CHIP = PartResolution(
    mentioned_part="CHIP1", load_status="LOADED", matched_doc_id="datasheet:chip",
    missing_variant_details="variant unknown",
)


def with_active(doc_id="datasheet:chip", resolution=RES_CHIP) -> CaseState:
    return CaseState(
        case_id="c", active_attachment=CatalogDatasheetRef(doc_id=doc_id), active_part_resolution=resolution
    )


def plan(catalog, text, ids=(), parts=()):
    return build_retrieval_plan(text, catalog, router_doc_ids=ids, router_mentioned_parts=parts)


def test_no_datasheet_before_or_after(catalog):
    choice = decide_datasheet(CaseState(case_id="c"), plan(catalog, "just a note"), catalog)
    assert choice.entry is None and choice.decision == "NONE" and choice.resolutions == ()


def test_a_new_verified_part_replaces_the_active_datasheet(catalog):
    choice = decide_datasheet(with_active(), plan(catalog, "now OTHER1 fails", parts=["OTHER1"]), catalog)
    assert choice.decision == "NEW" and choice.entry.doc_id == "datasheet:other"
    assert choice.previous_doc_id == "datasheet:chip"


def test_a_ready_part_mentioned_again_is_kept(catalog):
    choice = decide_datasheet(with_active(), plan(catalog, "CHIP1-A still hot", parts=["CHIP1-A"]), catalog)
    assert choice.decision == "KEPT" and choice.entry.doc_id == "datasheet:chip"
    assert active_resolution_for(choice, with_active()).mentioned_part == "CHIP1-A"


def test_b_follow_up_without_a_part_carries_datasheet_and_real_resolution(catalog):
    state = with_active()
    choice = decide_datasheet(state, plan(catalog, "I measured 3.3V on the rail"), catalog)
    assert choice.decision == "CARRIED" and choice.entry.doc_id == "datasheet:chip"
    assert choice.resolutions == (RES_CHIP,)
    assert active_resolution_for(choice, state) == RES_CHIP


@pytest.mark.parametrize("part, status", [("BIG1", "INELIGIBLE_EXCEEDS_MAX_PAGES_35"), ("CHIP2", "NOT_IN_CATALOG")])
def test_c_other_unusable_part_clears_the_pdf(catalog, part, status):
    choice = decide_datasheet(with_active(), plan(catalog, f"the {part} is dead", parts=[part]), catalog)
    assert choice.entry is None and choice.decision == "CLEARED"
    assert [r.load_status for r in choice.resolutions] == [status]
    assert active_resolution_for(choice, with_active()) is None


def test_lookalike_router_pick_does_not_attach_or_carry(catalog):
    # The Router picks datasheet:chip for a look-alike part: the v2 gate ignores it, the old PDF is dropped.
    choice = decide_datasheet(
        with_active(), plan(catalog, "CHIP1X fails", ids=["datasheet:chip"], parts=["CHIP1X"]), catalog
    )
    assert choice.entry is None and choice.decision == "CLEARED"


def test_old_and_new_both_named_lets_the_plan_decide(catalog):
    p = plan(catalog, "CHIP1 is fine, now OTHER1 fails", ids=["datasheet:other"], parts=["CHIP1", "OTHER1"])
    choice = decide_datasheet(with_active(), p, catalog)
    assert choice.entry.doc_id == "datasheet:other" and choice.decision == "NEW"
    assert {r.mentioned_part: r.load_status for r in choice.resolutions} == {"OTHER1": "LOADED", "CHIP1": "DROPPED_BY_BUDGET"}


def test_carry_over_of_a_removed_datasheet_fails_loudly(catalog):
    with pytest.raises(CaseStateError):
        decide_datasheet(with_active("datasheet:gone"), plan(catalog, "measured 3.3V"), catalog)
    with pytest.raises(CaseStateError):
        decide_datasheet(with_active("datasheet:big"), plan(catalog, "measured 3.3V"), catalog)


def test_merge_ordered_is_append_only_and_deduplicated():
    assert merge_ordered(["a", "b"], ["b", "c", "a", "d"]) == ["a", "b", "c", "d"]
    assert merge_ordered([], []) == []
