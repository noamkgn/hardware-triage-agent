"""Pure helpers for the v4.1 Streamlit UI (no streamlit import, no network, no API key needed).

Everything the UI shows is computed here so it can be unit-tested offline: cost estimates,
case-level metrics, display structures for a turn, user-facing error text, and a short
catalog summary. The v4 retrieval and vision metadata is read by attribute name only (no
`src.v4` import at runtime), so importing this module stays light: no pymupdf, no streamlit.
"""

import base64
import binascii
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from src.v2.agent import AgentGroundingError
from src.v2.catalog import Catalog
from src.v2.schemas import OutOfScopeResult, TriageResult
from src.v3.case_state import CaseState, TurnRecord, status_for

if TYPE_CHECKING:  # type hints only; never imported at runtime
    from src.v4.case_agent import V4RetrievalMeta
    from src.v4.vision import V4VisionMeta

# --- cost estimate -------------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelPrice:
    """USD per 1,000,000 tokens."""

    input: float
    cached_input: float
    output: float


# ASSUMPTION: illustrative rates, not an official price list. Verify them against your OpenAI
# pricing page and edit this table; an unknown model name gives no estimate (None), never a guess.
PRICING_USD_PER_1M: dict[str, ModelPrice] = {
    "gpt-6.2-sol": ModelPrice(input=2.50, cached_input=0.25, output=10.00),
}

COST_NOTE = (
    "Estimate only (est.): triage call tokens at an assumed price table. Router and query-embedding "
    "calls are not included."
)


def estimate_cost_usd(
    model: str,
    input_tokens: int | None,
    cached_tokens: int | None,
    output_tokens: int | None,
    pricing: dict[str, ModelPrice] | None = None,
) -> float | None:
    """Estimated USD for one call, or None if the model or the token counts are unknown.

    `cached_tokens` is a SUBSET of `input_tokens` in the Responses API, so the uncached part
    is `input - cached` and cached tokens are never charged twice.
    """
    price = (pricing if pricing is not None else PRICING_USD_PER_1M).get(model)
    if price is None or input_tokens is None or output_tokens is None:
        return None
    cached = min(max(cached_tokens or 0, 0), input_tokens)
    uncached_input = max(0, input_tokens - cached)
    return (uncached_input * price.input + cached * price.cached_input + output_tokens * price.output) / 1_000_000


def turn_cost_usd(record: TurnRecord, pricing: dict[str, ModelPrice] | None = None) -> float | None:
    return estimate_cost_usd(record.model, record.input_tokens, record.cached_tokens, record.output_tokens, pricing)


# --- case-level metrics --------------------------------------------------------------------------


@dataclass(frozen=True)
class CaseMetrics:
    turns: int
    max_turns: int
    total_tokens: int  # router + triage, known values only
    cached_tokens: int
    total_latency_ms: float
    est_cost_usd: float | None  # None when no turn could be priced
    cost_is_partial: bool  # some turns could not be priced


def summarize_case(case: CaseState, pricing: dict[str, ModelPrice] | None = None) -> CaseMetrics:
    costs = [turn_cost_usd(t, pricing) for t in case.turns]
    known = [c for c in costs if c is not None]
    return CaseMetrics(
        turns=case.turn_count,
        max_turns=case.max_turns,
        total_tokens=case.total_tokens,
        cached_tokens=sum(t.cached_tokens or 0 for t in case.turns),
        total_latency_ms=case.total_latency_ms,
        est_cost_usd=sum(known) if known else None,
        cost_is_partial=len(known) != len(costs) and bool(known),
    )


def format_cost(cost: float | None) -> str:
    return "n/a" if cost is None else f"~${cost:.4f} est."


# --- turn display structures -------------------------------------------------------------------


@dataclass(frozen=True)
class HypothesisView:
    statement: str
    grounding: str
    source_doc_ids: list[str]


@dataclass(frozen=True)
class StepView:
    number: int
    kind: str
    instruction: str
    requires_power_off: bool


@dataclass(frozen=True)
class TurnView:
    turn_number: int
    user_message: str
    outcome_type: str
    safety_warning: str | None
    # TRIAGE only
    category: str | None = None
    severity: str | None = None
    confidence: str | None = None
    scope_note: str | None = None
    hypotheses: list[HypothesisView] = field(default_factory=list)
    steps: list[StepView] = field(default_factory=list)
    missing_info: list[str] = field(default_factory=list)
    # OUT_OF_SCOPE only
    out_of_scope_domain: str | None = None
    reason: str | None = None
    suggested_redirect: str | None = None
    case_closed: bool = False  # the case status after THIS turn is not OPEN
    case_status_after: str = "OPEN"


def build_turn_view(case: CaseState, record: TurnRecord) -> TurnView:
    """Display structure for one turn of `case` (the case status is computed as of that turn)."""
    status_after = status_for(case.turns[: record.turn_number], case.max_turns)
    common = dict(
        turn_number=record.turn_number,
        user_message=record.user_message,
        outcome_type=record.outcome.outcome_type,
        safety_warning=record.outcome.payload.safety_warning,
        case_closed=status_after != "OPEN",
        case_status_after=status_after,
    )
    outcome = record.outcome
    if isinstance(outcome, OutOfScopeResult):
        p = outcome.payload
        return TurnView(
            **common,
            out_of_scope_domain=p.out_of_scope_domain,
            reason=p.reason,
            suggested_redirect=p.suggested_redirect,
        )
    assert isinstance(outcome, TriageResult)
    p = outcome.payload
    return TurnView(
        **common,
        category=p.category,
        severity=p.severity,
        confidence=p.confidence,
        scope_note=p.scope_note,
        hypotheses=[HypothesisView(h.statement, h.grounding, list(h.source_doc_ids)) for h in p.hypotheses],
        steps=[StepView(i, s.kind, s.instruction, s.requires_power_off) for i, s in enumerate(p.diagnostic_steps, 1)],
        missing_info=list(p.missing_info),
    )


@dataclass(frozen=True)
class RetrievalView:
    """v4 Hybrid RAG retrieval metadata of one turn (copied from `V4RetrievalMeta`)."""

    doc_id: str
    mode: str  # hybrid | bm25_only | bm25_fallback
    chunk_count: int
    chunk_ids: list[str]
    retrieved_approx_tokens: int
    card_approx_tokens: int
    retrieval_latency_ms: float
    fallback_reason: str | None


@dataclass(frozen=True)
class VisionView:
    """v4.1 vision metadata of one turn (copied from `V4VisionMeta`)."""

    triggered: bool
    trigger_mode: str  # none | fast_path | tool_pull
    doc_id: str | None
    requested_pages: list[int]
    rendered_pages: list[int]
    dpi: int
    detail: str
    total_png_bytes: int
    render_latency_ms: float
    reason: str | None


@dataclass(frozen=True)
class InspectorView:
    datasheet_decision: str
    loaded_doc_ids: list[str]
    router_selected_doc_ids: list[str]
    router_mentioned_parts: list[str]
    triggered_safety_rules: list[str]
    validation_overrides: list[str]
    router_and_retrieval_ms: float  # total minus the triage call (Router, file upload, document loading)
    triage_ms: float
    total_ms: float
    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None
    router_tokens: int | None
    combined_tokens: int | None
    est_cost_usd: float | None
    retrieval: RetrievalView | None = None  # v4 only
    vision: VisionView | None = None  # v4.1 only


def build_inspector_view(
    record: TurnRecord,
    pricing: dict[str, ModelPrice] | None = None,
    *,
    retrieval: "V4RetrievalMeta | None" = None,
    vision: "V4VisionMeta | None" = None,
) -> InspectorView:
    retrieval_view = (
        RetrievalView(
            doc_id=retrieval.doc_id,
            mode=retrieval.mode,
            chunk_count=retrieval.chunk_count,
            chunk_ids=list(retrieval.chunk_ids),
            retrieved_approx_tokens=retrieval.retrieved_approx_tokens,
            card_approx_tokens=retrieval.card_approx_tokens,
            retrieval_latency_ms=retrieval.retrieval_latency_ms,
            fallback_reason=retrieval.fallback_reason,
        )
        if retrieval is not None
        else None
    )
    vision_view = (
        VisionView(
            triggered=vision.triggered,
            trigger_mode=vision.trigger_mode,
            doc_id=vision.doc_id,
            requested_pages=list(vision.requested_pages),
            rendered_pages=list(vision.rendered_pages),
            dpi=vision.dpi,
            detail=vision.detail,
            total_png_bytes=vision.total_png_bytes,
            render_latency_ms=vision.render_latency_ms,
            reason=vision.reason,
        )
        if vision is not None
        else None
    )
    return InspectorView(
        datasheet_decision=record.datasheet_decision,
        loaded_doc_ids=list(record.loaded_doc_ids),
        router_selected_doc_ids=list(record.router_selected_doc_ids),
        router_mentioned_parts=list(record.router_mentioned_parts),
        triggered_safety_rules=list(record.triggered_safety_rules),
        validation_overrides=[f"{o.model_dump(mode='json')}" for o in record.outcome.validation_overrides],
        router_and_retrieval_ms=max(0.0, record.total_latency_ms - record.triage_latency_ms),
        triage_ms=record.triage_latency_ms,
        total_ms=record.total_latency_ms,
        input_tokens=record.input_tokens,
        output_tokens=record.output_tokens,
        cached_tokens=record.cached_tokens,
        router_tokens=record.router_total_tokens,
        combined_tokens=record.combined_total_tokens,
        est_cost_usd=turn_cost_usd(record, pricing),
        retrieval=retrieval_view,
        vision=vision_view,
    )


# --- PNG data URLs -------------------------------------------------------------------------------

_PNG_DATA_URL_PREFIX = "data:image/png;base64,"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def decode_data_url_png(data_url: str) -> bytes | None:
    """Raw PNG bytes of a `data:image/png;base64,...` URL, or None if it is malformed or not a PNG."""
    if not isinstance(data_url, str) or not data_url.startswith(_PNG_DATA_URL_PREFIX):
        return None
    try:
        raw = base64.b64decode(data_url[len(_PNG_DATA_URL_PREFIX):], validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw if raw.startswith(_PNG_SIGNATURE) else None


# --- markdown safety -----------------------------------------------------------------------------

_MARKDOWN_SPECIAL = re.compile(r"([\\*_`\[\]#<>$~|])")


def escape_markdown(text: str) -> str:
    """Backslash-escape Markdown specials in ONE pass so model text renders as plain text.

    Used for text placed in Markdown-based widgets such as `st.error`. A single `re.sub`
    guarantees a backslash is never escaped twice. HTML is never enabled by the UI.
    """
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


# --- errors --------------------------------------------------------------------------------------


class MissingApiKeyError(RuntimeError):
    """OPENAI_API_KEY is not configured."""


def format_user_error(exc: Exception) -> str:
    """A clear one-paragraph message for the user. Never includes a traceback."""
    import openai
    from pydantic import ValidationError

    from src.v2.agent import AgentError
    from src.v2.file_cache import FileCacheError
    from src.v2.router import RouterError
    from src.v3.case_agent import MessageTooLongError
    from src.v3.case_state import CaseClosedError, CaseStateError

    if isinstance(exc, ValidationError):
        # Raised when the model's output (or a router/triage payload built from it) fails the schema.
        # The raw pydantic dump is deliberately not shown.
        return (
            "The model returned an invalid or incomplete answer, so it was rejected "
            "(nothing was saved and the turn was not used). Try again or rephrase."
        )
    if isinstance(exc, MessageTooLongError):
        return f"{exc} (the turn was not used)."
    if isinstance(exc, MissingApiKeyError) or "OPENAI_API_KEY" in str(exc):
        return "OPENAI_API_KEY is missing. Add it to the .env file in the project root and restart the app."
    if isinstance(exc, CaseClosedError):
        return f"This case is closed ({exc.status}). Start a new case from the sidebar."
    if isinstance(exc, CaseStateError):
        return f"The case or document data is inconsistent: {exc} (the turn was not used)."
    if isinstance(exc, AgentGroundingError):
        return (
            "The model's answer cited a document that was not loaded for this turn, so it was rejected "
            f"(nothing was saved and the turn was not used). Try again or rephrase. Details: {exc}"
        )
    if isinstance(exc, openai.AuthenticationError):
        return "OpenAI rejected the API key. Check OPENAI_API_KEY in the .env file."
    if isinstance(exc, openai.RateLimitError):
        return "OpenAI rate limit or quota reached. Wait a moment and try again (the turn was not used)."
    if isinstance(exc, openai.APITimeoutError):
        return "The OpenAI request timed out. Try again (the turn was not used)."
    if isinstance(exc, openai.APIConnectionError):
        return "Could not reach OpenAI. Check your network connection and try again (the turn was not used)."
    if isinstance(exc, openai.APIStatusError):
        return f"The OpenAI API returned an error (HTTP {exc.status_code}). Try again (the turn was not used)."
    if isinstance(exc, (RouterError, AgentError)):
        return f"The model returned an unusable answer: {exc} (the turn was not used)."
    if isinstance(exc, FileCacheError):
        return f"The datasheet file could not be prepared: {exc} (the turn was not used)."
    if isinstance(exc, ValueError):
        return f"Invalid input: {exc}"
    return f"Unexpected error ({type(exc).__name__}): {exc} (the turn was not used)."


# --- catalog summary -------------------------------------------------------------------------


@dataclass(frozen=True)
class CatalogItem:
    doc_id: str
    title: str
    detail: str  # part numbers for datasheets, otherwise empty


@dataclass(frozen=True)
class CatalogSummary:
    datasheets: list[CatalogItem]
    playbooks: list[CatalogItem]
    safety_sops: list[CatalogItem]


def summarize_catalog(catalog: Catalog) -> CatalogSummary:
    """Short lists of the usable (eligible) documents, in catalog order."""

    def items(doc_type: str, with_parts: bool = False) -> list[CatalogItem]:
        return [
            CatalogItem(d.doc_id, d.title, ", ".join(d.part_numbers[:4]) if with_parts else "")
            for d in catalog.by_type(doc_type, eligible_only=True)  # type: ignore[arg-type]
        ]

    return CatalogSummary(items("DATASHEET", True), items("PLAYBOOK"), items("SAFETY_SOP"))
