"""Streamlit UI for the v3 multi-turn hardware triage agent.

Run (user-run; do not leave a server running in an agent shell):

    .venv/Scripts/python.exe -m streamlit run app/ui.py

No triage or prompt logic lives here: this file only calls `start_case` / `run_turn` and
renders what `app/ui_helpers.py` computes. User and model text is rendered with `st.text`;
the one exception is `safety_warning`, shown inside `st.error` after `escape_markdown`.
`unsafe_allow_html` is never used.
"""

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(PROJECT_ROOT / ".env")

from app.ui_helpers import (  # noqa: E402
    COST_NOTE,
    MissingApiKeyError,
    TurnView,
    build_inspector_view,
    build_turn_view,
    escape_markdown,
    format_cost,
    format_user_error,
    summarize_case,
    summarize_catalog,
)
from src.v2.agent import DEFAULT_MAX_RETRIES  # noqa: E402
from src.v2.catalog import Catalog, load_catalog  # noqa: E402
from src.v2.file_cache import OpenAIFileCache  # noqa: E402
from src.v3.case_agent import run_turn  # noqa: E402
from src.v3.case_state import CaseState, start_case  # noqa: E402

CATALOG_PATH = PROJECT_ROOT / "data" / "catalog.json"
SEVERITY_COLORS = {"CRITICAL": "red", "HIGH": "orange", "MEDIUM": "blue", "LOW": "green"}

st.set_page_config(page_title="Hardware Triage Agent", page_icon="🛠️", layout="wide")


# --- cached resources (kept separate so the page works without an API key) ----------------------

# Loads and caches the hardware catalog from JSON.
@st.cache_resource
def get_catalog() -> Catalog:
    return load_catalog(CATALOG_PATH)

# Initializes and caches the OpenAI client and shared file cache.
@st.cache_resource
def get_openai_resources() -> tuple[object, OpenAIFileCache]:
    """The OpenAI client and the shared file cache. Only called when a key is configured."""
    from openai import OpenAI

    return OpenAI(api_key=os.environ["OPENAI_API_KEY"], max_retries=DEFAULT_MAX_RETRIES), OpenAIFileCache(repo_root=PROJECT_ROOT)

# Checks whether a non-empty OpenAI API key is configured.
def api_key_present() -> bool:
    return bool(os.getenv("OPENAI_API_KEY", "").strip())


# --- session state -------------------------------------------------------------------------------

# Resets session state to start a fresh case and clear errors.
def new_case() -> None:
    st.session_state["case"] = start_case()
    st.session_state["error"] = None


if "case" not in st.session_state:
    new_case()

case: CaseState = st.session_state["case"]


# --- rendering ---------------------------------------------------------------------------------

# Renders the sidebar with case status, safety SOPs, LLMOps metrics, and catalog.
def render_sidebar(case: CaseState, catalog: Catalog) -> None:
    with st.sidebar:
        st.title("Hardware Triage")
        if st.button("New Case", use_container_width=True):
            new_case()
            st.rerun()

        st.subheader("Case")
        st.write(f"Status: **{case.status}**")
        st.write(f"Turn **{case.turn_count} / {case.max_turns}**")

        last = case.turns[-1] if case.turns else None
        datasheet = case.active_attachment.doc_id if case.active_attachment else "none"
        st.write(f"Active datasheet: `{datasheet}`")
        st.write(f"Last decision: `{last.datasheet_decision if last else '-'}`")

        if case.sticky_safety_doc_ids:
            st.error("Sticky Safety SOPs active:\n\n" + "\n".join(f"- `{d}`" for d in case.sticky_safety_doc_ids))

        metrics = summarize_case(case)
        st.subheader("LLMOps (case)")
        st.metric("Tokens (router + triage)", f"{metrics.total_tokens:,}")
        st.metric("Cached tokens", f"{metrics.cached_tokens:,}")
        st.metric("Response time", f"{metrics.total_latency_ms / 1000:.1f} s")
        st.metric("Cost", format_cost(metrics.est_cost_usd))
        st.caption(COST_NOTE + (" Some turns could not be priced." if metrics.cost_is_partial else ""))

        with st.expander("Supported Catalog"):
            summary = summarize_catalog(catalog)
            st.markdown("**Datasheets**")
            for item in summary.datasheets:
                st.text(f"{item.doc_id}\n  parts: {item.detail}")
            st.markdown("**Playbooks**")
            for item in summary.playbooks:
                st.text(item.doc_id)
            st.markdown("**Safety SOPs**")
            for item in summary.safety_sops:
                st.text(item.doc_id)

# Displays triage results: severity, hypotheses, diagnostic steps, and missing info.
def render_triage(view: TurnView) -> None:
    color = SEVERITY_COLORS.get(view.severity or "", "gray")
    st.markdown(f"Severity: :{color}[**{view.severity}**] | Category: **{view.category}** | Confidence: **{view.confidence}**")
    if view.scope_note:
        st.caption("Scope note:")
        st.text(view.scope_note)

    st.markdown("**Hypotheses**")
    for h in view.hypotheses:
        sources = ", ".join(h.source_doc_ids) if h.source_doc_ids else "no document"
        st.text(f"- {h.statement}")
        st.caption(f"{h.grounding} ({sources})")

    st.markdown("**Diagnostic steps**")
    for step in view.steps:
        if step.requires_power_off:
            st.markdown(f"{step.number}. :red[**POWER OFF REQUIRED**] `{step.kind}`")
        else:
            st.markdown(f"{step.number}. `{step.kind}`")
        st.text(step.instruction)

    if view.missing_info:
        st.markdown("**Missing info**")
        for item in view.missing_info:
            st.text(f"- {item}")

# Displays an out-of-scope warning, redirect suggestion, and case status.
def render_out_of_scope(view: TurnView) -> None:
    st.warning(f"Out of scope: {view.out_of_scope_domain}")
    st.text(view.reason or "")
    st.caption("Suggested redirect:")
    st.text(view.suggested_redirect or "")
    if view.case_closed:
        st.info(f"The case is closed ({view.case_status_after}). Use New Case to start another.")
    else:
        st.info("The case stays open: you can continue with a hardware question.")

# Renders an expandable LLMOps and grounding debug panel for a turn.
def render_inspector(record) -> None:
    ins = build_inspector_view(record)
    with st.expander("LLMOps & Grounding Inspector"):
        st.write(f"Datasheet decision: `{ins.datasheet_decision}`")
        st.write(f"Loaded doc_ids: {ins.loaded_doc_ids or '[]'}")
        st.write(f"Router selected: {ins.router_selected_doc_ids or '[]'}")
        st.write(f"Router mentioned parts: {ins.router_mentioned_parts or '[]'}")
        st.write(f"Triggered safety rules: {ins.triggered_safety_rules or '[]'}")
        st.write(f"Validation overrides: {ins.validation_overrides or '[]'}")
        st.write(
            f"Time: router+retrieval {ins.router_and_retrieval_ms:.0f} ms | triage {ins.triage_ms:.0f} ms | "
            f"total {ins.total_ms:.0f} ms"
        )
        st.write(
            f"Tokens: input {ins.input_tokens} | output {ins.output_tokens} | cached {ins.cached_tokens} | "
            f"router {ins.router_tokens} | combined {ins.combined_tokens}"
        )
        st.write(f"Cost: {format_cost(ins.est_cost_usd)}")

# Renders the full chat history, including safety warnings and turn inspectors.
def render_history(case: CaseState) -> None:
    for record in case.turns:
        view = build_turn_view(case, record)
        with st.chat_message("user"):
            st.text(view.user_message)
        with st.chat_message("assistant"):
            if view.safety_warning:
                st.error(f"**SAFETY WARNING**\n\n{escape_markdown(view.safety_warning)}")
            if view.outcome_type == "TRIAGE":
                render_triage(view)
            else:
                render_out_of_scope(view)
            render_inspector(record)


# --- page --------------------------------------------------------------------------------------

# Main page execution flow: loads catalog, renders UI, handles chat input, and runs agent turns.

try:
    catalog = get_catalog()
except Exception as exc:  # the page must stay usable; show the problem instead of crashing
    st.error(f"Could not load the catalog ({CATALOG_PATH}): {exc}")
    st.stop()

render_sidebar(case, catalog)
st.header("Hardware Triage Agent (multi-turn)")

has_key = api_key_present()
if not has_key:
    st.warning("OPENAI_API_KEY is not set. Add it to the .env file in the project root and restart the app.")

render_history(case)

if st.session_state.get("error"):
    st.error(st.session_state["error"])

if case.status != "OPEN":
    placeholder = f"Case closed ({case.status}). Use New Case in the sidebar."
elif not has_key:
    placeholder = "Set OPENAI_API_KEY to enable input."
else:
    placeholder = "Describe the hardware problem or add a follow-up..."
    if case.turns:
        placeholder = "Add a follow-up (measurement, observation, correction)..."

message = st.chat_input(placeholder, disabled=case.status != "OPEN" or not has_key)

if message:
    with st.chat_message("user"):
        st.text(message)
    try:
        if not has_key:
            raise MissingApiKeyError("OPENAI_API_KEY is missing.")
        client, file_cache = get_openai_resources()
        with st.spinner("Routing, retrieving documents and triaging..."):
            result = run_turn(case, message, catalog, client, file_cache, PROJECT_ROOT)
    except Exception as exc:  # shown as a clean message; the CaseState is untouched
        st.session_state["error"] = format_user_error(exc)
        st.error(st.session_state["error"])
    else:
        st.session_state["case"] = result.state
        st.session_state["error"] = None
        st.rerun()
