"""Offline tests for app/ui_helpers.py and a syntax check of app/ui.py (no API, no Streamlit server)."""

import py_compile
from pathlib import Path

import httpx2 as httpx
import openai
import pytest

from app import ui_helpers as h
from src.v2.agent import AgentError, AgentGroundingError
from src.v2.router import RouterError
from src.v2.schemas import OutOfScopeResult, TriageResult
from src.v3.case_state import CaseClosedError
from tests.test_agent_v2 import api_error
from tests.test_case_state_v3 import record, state_with
from tests.v3_support import catalog, make_catalog, out_of_scope_payload, triage_payload  # noqa: F401

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PRICES = {"m": h.ModelPrice(input=10.0, cached_input=1.0, output=20.0)}


def rec(n=1, **updates):
    return record(n).model_copy(update={"model": "m", **updates})


# --- cost ----------------------------------------------------------------------------------------


def test_cost_counts_cached_tokens_once():
    # 1000 input of which 400 cached: 600 uncached * 10 + 400 cached * 1 + 100 output * 20 (per 1M).
    cost = h.estimate_cost_usd("m", 1000, 400, 100, PRICES)
    assert cost == pytest.approx((600 * 10 + 400 * 1 + 100 * 20) / 1_000_000)
    assert cost < h.estimate_cost_usd("m", 1000, 0, 100, PRICES)  # caching makes it cheaper, never dearer


def test_cost_edge_cases():
    assert h.estimate_cost_usd("unknown-model", 1000, 0, 10, PRICES) is None
    assert h.estimate_cost_usd("m", None, 0, 10, PRICES) is None
    assert h.estimate_cost_usd("m", 100, None, 0, PRICES) == pytest.approx(100 * 10 / 1_000_000)
    assert h.estimate_cost_usd("m", 100, 500, 0, PRICES) == pytest.approx(100 * 1 / 1_000_000)  # cached clamped
    assert h.estimate_cost_usd("gpt-6.2-sol", 10, 0, 10) is not None  # default table knows the triage model
    assert h.format_cost(None) == "n/a" and h.format_cost(0.5).endswith("est.")


def test_turn_cost_uses_the_triage_fields_only():
    r = rec(input_tokens=1000, cached_tokens=250, output_tokens=50, router_total_tokens=99999)
    assert h.turn_cost_usd(r, PRICES) == pytest.approx(h.estimate_cost_usd("m", 1000, 250, 50, PRICES))
    assert h.turn_cost_usd(rec(model="other", input_tokens=1, output_tokens=1), PRICES) is None


# --- case metrics ----------------------------------------------------------------------------


def test_summarize_case_totals_and_partial_cost():
    t1 = rec(1, input_tokens=1000, cached_tokens=0, output_tokens=100, combined_total_tokens=1500, total_latency_ms=100.0)
    t2 = rec(2, input_tokens=1000, cached_tokens=800, output_tokens=100, combined_total_tokens=1600, total_latency_ms=50.0)
    m = h.summarize_case(state_with([t1, t2]), PRICES)
    assert (m.turns, m.max_turns, m.total_tokens, m.cached_tokens, m.total_latency_ms) == (2, 5, 3100, 800, 150.0)
    assert m.est_cost_usd == pytest.approx(h.estimate_cost_usd("m", 1000, 0, 100, PRICES) + h.estimate_cost_usd("m", 1000, 800, 100, PRICES))
    assert not m.cost_is_partial

    partial = h.summarize_case(state_with([t1, rec(2, model="x", input_tokens=5, output_tokens=5)]), PRICES)
    assert partial.cost_is_partial and partial.est_cost_usd == pytest.approx(h.turn_cost_usd(t1, PRICES))


def test_summarize_empty_and_unpriced_case():
    empty = h.summarize_case(state_with([]))
    assert empty.turns == 0 and empty.total_tokens == 0 and empty.est_cost_usd is None and not empty.cost_is_partial
    unpriced = h.summarize_case(state_with([rec(1)]), PRICES)  # tokens unknown
    assert unpriced.est_cost_usd is None and not unpriced.cost_is_partial


# --- turn views ----------------------------------------------------------------------------------


def test_triage_turn_view():
    payload = triage_payload(
        ["safety:smoke"], safety_warning="Smoke hazard.", severity="CRITICAL",
        diagnostic_steps=[
            {"kind": "SAFETY", "requires_power_off": True, "instruction": "Power off."},
            {"kind": "MEASUREMENT", "requires_power_off": False, "instruction": "Measure the rail."},
        ],
    )
    r = rec(1, outcome=TriageResult(payload=payload, loaded_doc_ids=["safety:smoke"]))
    view = h.build_turn_view(state_with([r]), r)
    assert view.outcome_type == "TRIAGE" and view.severity == "CRITICAL" and view.category == "POWER"
    assert view.safety_warning == "Smoke hazard." and not view.case_closed and view.case_status_after == "OPEN"
    assert [(s.number, s.kind, s.requires_power_off) for s in view.steps] == [(1, "SAFETY", True), (2, "MEASUREMENT", False)]
    assert view.hypotheses[0].source_doc_ids == ["safety:smoke"] and view.hypotheses[0].grounding == "DOCUMENT_GROUNDED"
    assert view.missing_info == ["Scope capture of the rail"] and view.reason is None


def test_out_of_scope_turn_view_open_and_closed():
    first = record(1, oos=True)
    closed = h.build_turn_view(state_with([first]), first)
    assert closed.outcome_type == "OUT_OF_SCOPE" and closed.case_closed and closed.case_status_after == "CLOSED_OUT_OF_SCOPE"
    assert closed.reason == "Sourcing." and closed.suggested_redirect == "Procurement." and closed.steps == []
    assert closed.out_of_scope_domain == "BOM_SOURCING" and closed.severity is None

    turns = [record(1), record(2, oos=True)]
    still_open = h.build_turn_view(state_with(turns), turns[1])
    assert not still_open.case_closed and still_open.case_status_after == "OPEN"
    assert isinstance(turns[1].outcome, OutOfScopeResult)


def test_last_turn_view_reports_max_turns_closure():
    turns = [record(i) for i in range(1, 3)]
    case = state_with(turns, max_turns=2)
    assert h.build_turn_view(case, turns[0]).case_status_after == "OPEN"
    assert h.build_turn_view(case, turns[1]).case_status_after == "CLOSED_MAX_TURNS"


def test_inspector_view():
    r = rec(
        3, datasheet_decision="CARRIED", loaded_doc_ids=["datasheet:chip"], router_selected_doc_ids=["x"],
        router_mentioned_parts=["CHIP1"], triggered_safety_rules=["BURNING_OR_SMOKE"],
        input_tokens=1000, output_tokens=100, cached_tokens=600, router_total_tokens=300,
        combined_total_tokens=1500, triage_latency_ms=400.0, total_latency_ms=700.0,
    )
    v = h.build_inspector_view(r, PRICES)
    assert v.datasheet_decision == "CARRIED" and v.loaded_doc_ids == ["datasheet:chip"]
    assert v.router_selected_doc_ids == ["x"] and v.router_mentioned_parts == ["CHIP1"]
    assert v.triggered_safety_rules == ["BURNING_OR_SMOKE"] and v.validation_overrides == []
    assert (v.triage_ms, v.router_and_retrieval_ms, v.total_ms) == (400.0, 300.0, 700.0)
    assert (v.input_tokens, v.output_tokens, v.cached_tokens, v.router_tokens, v.combined_tokens) == (1000, 100, 600, 300, 1500)
    assert v.est_cost_usd == pytest.approx(h.estimate_cost_usd("m", 1000, 600, 100, PRICES))


# --- errors ------------------------------------------------------------------------------------------


def test_format_user_error_known_cases():
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    cases = [
        (AgentGroundingError("cited datasheet:x"), "cited a document that was not loaded"),
        (h.MissingApiKeyError("x"), "OPENAI_API_KEY is missing"),
        (ValueError("OPENAI_API_KEY is missing. Check your .env file."), "OPENAI_API_KEY is missing"),
        (CaseClosedError("CLOSED_MAX_TURNS"), "case is closed (CLOSED_MAX_TURNS)"),
        (api_error(429, "slow down"), "rate limit"),
        (api_error(500, "oops"), "HTTP 500"),
        (openai.APITimeoutError(request=request), "timed out"),
        (openai.APIConnectionError(request=request), "Could not reach OpenAI"),
        (RouterError("bad"), "unusable answer"),
        (AgentError("no output"), "unusable answer"),
        (ValueError("user_message cannot be empty."), "Invalid input"),
        (KeyError("k"), "Unexpected error (KeyError)"),
    ]
    for exc, fragment in cases:
        message = h.format_user_error(exc)
        assert fragment in message, (exc, message)
        assert "Traceback" not in message


def test_authentication_error_message():
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    exc = openai.AuthenticationError("bad key", response=httpx.Response(401, request=request), body=None)
    assert "rejected the API key" in h.format_user_error(exc)


# --- catalog summary ---------------------------------------------------------------------------------


def test_summarize_catalog_lists_only_eligible_documents(catalog):
    s = h.summarize_catalog(catalog)
    assert [i.doc_id for i in s.datasheets] == ["datasheet:chip", "datasheet:other"]  # not the ineligible one
    assert s.datasheets[0].detail == "CHIP1"
    assert [i.doc_id for i in s.playbooks] == ["playbook:power", "playbook:uart"]
    assert [i.doc_id for i in s.safety_sops] == ["safety:smoke"]


def test_summarize_real_catalog():
    from src.v2.catalog import load_catalog

    s = h.summarize_catalog(load_catalog(PROJECT_ROOT / "data" / "catalog.json"))
    assert "datasheet:max485" in [i.doc_id for i in s.datasheets] and "datasheet:lm75b" not in [i.doc_id for i in s.datasheets]
    assert len(s.playbooks) == 5 and len(s.safety_sops) == 2


# --- ui.py ---------------------------------------------------------------------------------------------


def test_ui_compiles_without_running_streamlit(tmp_path):
    py_compile.compile(str(PROJECT_ROOT / "app" / "ui.py"), cfile=str(tmp_path / "ui.pyc"), doraise=True)
    py_compile.compile(str(PROJECT_ROOT / "app" / "ui_helpers.py"), cfile=str(tmp_path / "h.pyc"), doraise=True)


def test_ui_never_uses_unsafe_html():
    assert "unsafe_allow_html=" not in (PROJECT_ROOT / "app" / "ui.py").read_text(encoding="utf-8")


def test_helpers_do_not_import_streamlit():
    source = (PROJECT_ROOT / "app" / "ui_helpers.py").read_text(encoding="utf-8")
    assert "import streamlit" not in source and "from streamlit" not in source


# --- escape_markdown -----------------------------------------------------------------------------


def test_escape_markdown_escapes_each_special_character_once():
    for ch in "*_`[]#<>$~|":
        assert h.escape_markdown(ch) == "\\" + ch
    assert h.escape_markdown("plain text 3.3 V, (ok)!") == "plain text 3.3 V, (ok)!"
    assert h.escape_markdown("") == ""


def test_escape_markdown_does_not_double_escape_backslashes():
    assert h.escape_markdown("\\") == "\\\\"  # one backslash becomes exactly two
    assert h.escape_markdown("a\\*b") == "a\\\\\\*b"  # backslash escaped once, then the star once


def test_escape_markdown_comparison_signs_and_units():
    assert h.escape_markdown("R < 5 ohms and I > 100 mA") == r"R \< 5 ohms and I \> 100 mA"
    assert h.escape_markdown("< 5 Ω") == r"\< 5 Ω"


def test_escape_markdown_neutralizes_html_and_markdown_attempts():
    assert h.escape_markdown("<script>alert(1)</script>") == r"\<script\>alert(1)\</script\>"
    assert h.escape_markdown("[link](http://x)") == r"\[link\](http://x)"
    assert h.escape_markdown("**bold**") == r"\*\*bold\*\*"
    assert h.escape_markdown("~~gone~~ $x$ a|b `c` # h") == r"\~\~gone\~\~ \$x\$ a\|b \`c\` \# h"


def test_ui_puts_the_escaped_safety_warning_inside_st_error():
    source = (PROJECT_ROOT / "app" / "ui.py").read_text(encoding="utf-8")
    assert 'st.error(f"**SAFETY WARNING**\\n\\n{escape_markdown(view.safety_warning)}")' in source
    assert 'st.error("SAFETY WARNING")' not in source
