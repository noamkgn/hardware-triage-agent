"""Multi-turn orchestrator for v4: the v3 flow with Hybrid RAG instead of an attached PDF.

Per turn: Router -> v2 `build_retrieval_plan` -> datasheet carry-over decision (all against the
in-memory `build_v4_catalog` overlay) -> Component Card + retrieved excerpts of the active
datasheet -> one Responses API call with a cache-friendly input -> grounding check.

Vision (Stage 4.2, `enable_vision=True`): when the active datasheet has figure pages, the visual index
and the `inspect_datasheet_pages` tool are passed on EVERY such turn (so the cached prefix never flips).
  * Fast-Path: the user names "Fig N" -> those pages are rendered into the user report, one API call,
    `tool_choice="none"`.
  * Agentic Pull: otherwise Round 1 runs with `tool_choice="auto"`; if the model calls the tool, the
    pages are rendered into a `function_call_output` and Round 2 (`tool_choice="none"`) answers. At most
    one pull per turn. Text-only turns still cost exactly one API call.
`V4TurnResult.vision` is never None: it says what happened (`reason` explains every non-trigger, e.g.
"disabled", "no_datasheet", "pdf_not_found", "no_visual_pages", "invalid_tool_call: ...").

Like v3, `run_turn` never mutates the state it is given and repairs nothing silently: any
exception leaves the caller's `CaseState` untouched and no turn is consumed.
"""

import json
import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from src.v2.agent import (
    DEFAULT_ROUTER_TIMEOUT_SEC,
    DEFAULT_TIMEOUT_SEC,
    TRIAGE_MODEL,
    AgentError,
    RouterEffort,
    TriageEffort,
    failure_detail,
    load_markdown_docs,
    verify_model_grounding,
)
from src.v2.catalog import (
    PROJECT_ROOT,
    Catalog,
    CatalogEntry,
    build_retrieval_plan,
    load_catalog,
)
from src.v2.router import ROUTER_MODEL
from src.v2.schemas import ModelTriageOutput, OutOfScopeResult, TriagePayload, TriageResult
from src.v3.carry_over import DatasheetChoice, active_resolution_for, decide_datasheet, merge_ordered
from src.v3.case_agent import (
    _ROUTER_EFFORTS,
    _TRIAGE_EFFORTS,
    MAX_USER_MESSAGE_CHARS,
    MessageTooLongError,
    _default_client,
    _entries_for,
    _sum_known,
)
from src.v3.case_state import (
    CaseClosedError,
    CaseState,
    CaseStateError,
    CatalogDatasheetRef,
    TurnRecord,
    status_for,
)
from src.v3.history import build_router_case_context
from src.v3.prompts import build_turn_state_text
from src.v3.router_turn import route_turn
from src.v4.ingestion import IngestedDocEntry, IngestionManifest, load_manifest
from src.v4.prompts import build_v4_instructions, build_v4_turn_input, render_v4_history_messages
from src.v4.retriever import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_RRF_K,
    DEFAULT_TOP_K,
    load_doc_card,
    make_openai_embedder,
    retrieve_chunks,
)
from src.v4.vision import (
    DEFAULT_VISION_DETAIL,
    DEFAULT_VISION_DPI,
    MAX_VISION_PAGES_PER_TURN,
    DocumentVisualIndex,
    RenderedPageImage,
    V4VisionMeta,
    build_visual_index,
    render_pdf_pages,
    resolve_pdf_path,
    select_fast_path_pages,
)

__all__ = [
    "INSPECT_DATASHEET_PAGES_TOOL",
    "MAX_TURNS_V4",
    "MAX_USER_MESSAGE_CHARS",
    "CaseClosedError",
    "CaseStateError",
    "MessageTooLongError",
    "V4RetrievalMeta",
    "V4TurnResult",
    "V4VisionMeta",
    "build_v4_catalog",
    "run_turn",
    "start_case_v4",
]

MAX_TURNS_V4 = 10
DEFAULT_MANIFEST_RELATIVE_PATH = Path("data") / "ingested" / "manifest.json"

# Bound to the active datasheet of the turn: the model can pass page numbers only, never a doc_id or path.
INSPECT_DATASHEET_PAGES_TOOL: dict[str, Any] = {
    "type": "function",
    "name": "inspect_datasheet_pages",
    "description": (
        "Render 1 or 2 pages of the active datasheet as images so you can read a curve, schematic, "
        "pinout drawing or timing diagram that is not stated in the text. Use the page numbers listed "
        "in <datasheet_visual_index>."
    ),
    "strict": True,
    "parameters": {
        "type": "object",
        "properties": {
            "pages": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "1-indexed page numbers of the active datasheet (1 or 2 pages).",
            }
        },
        "required": ["pages"],
        "additionalProperties": False,
    },
}


def start_case_v4(case_id: str | None = None, max_turns: int = MAX_TURNS_V4) -> CaseState:
    """A new, empty, OPEN case with the v4 turn limit. A random id is generated when none is given."""
    if case_id is None:
        from uuid import uuid4

        case_id = uuid4().hex
    return CaseState(case_id=case_id, max_turns=max_turns)


class V4RetrievalMeta(BaseModel):
    """What retrieval did on one turn (only present when a datasheet was active)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str
    mode: Literal["hybrid", "bm25_only", "bm25_fallback"]
    chunk_ids: tuple[str, ...]
    chunk_count: int
    retrieved_approx_tokens: int
    card_approx_tokens: int
    retrieval_latency_ms: float
    fallback_reason: str | None = None


class V4TurnResult(BaseModel):
    """The new state, the record of the turn that produced it, and the retrieval metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    state: CaseState
    record: TurnRecord
    retrieval: V4RetrievalMeta | None = None
    vision: V4VisionMeta | None = None  # set by run_turn on every turn; None only for hand-built results


# --------------------------------------------------------------------------- #
# Catalog overlay
# --------------------------------------------------------------------------- #


def _drop_ineligible_sentences(summary: str) -> str:
    """Remove sentences that describe the old PDF-attachment ineligibility."""
    sentences = re.split(r"(?<=\.)\s+", summary.strip())
    return " ".join(s for s in sentences if "ineligible" not in s.lower())


def _synthesize_entry(doc: IngestedDocEntry) -> CatalogEntry:
    """A catalog entry for a manifest datasheet that data/catalog.json does not list."""
    return CatalogEntry(
        doc_id=doc.doc_id,
        doc_type="DATASHEET",
        title=doc.title,
        manufacturer=doc.manufacturer,
        relative_path=doc.source_pdf,
        sha256=doc.source_sha256,
        page_count=doc.page_count,
        eligible=True,
        ineligible_reason=None,
        summary=doc.title,  # the manifest has no summary; the title is the only honest text
        triggers=(),
        part_numbers=doc.part_numbers,
        aliases=doc.aliases,
        variants=doc.variants,
    )


def build_v4_catalog(catalog: Catalog, manifest: IngestionManifest) -> Catalog:
    """In-memory overlay of `catalog` for v4. Pure, deterministic and idempotent; nothing is written.

    * A catalog DATASHEET that is eligible in `manifest` becomes eligible (no page limit applies to
      text retrieval) and loses stale "ineligible" sentences in its summary.
    * An eligible manifest datasheet missing from the catalog is synthesized, sorted by doc_id,
      and appended after the existing documents.
    * Datasheets the manifest does not list, or lists as ineligible, are left exactly as they are.
    """
    eligible = {d.doc_id: d for d in manifest.documents if d.eligible}
    documents: list[CatalogEntry] = []
    for entry in catalog.documents:
        if entry.doc_type == "DATASHEET" and entry.doc_id in eligible:
            entry = entry.model_copy(
                update={
                    "eligible": True,
                    "ineligible_reason": None,
                    "summary": _drop_ineligible_sentences(entry.summary),
                }
            )
        documents.append(entry)
    known = {e.doc_id for e in catalog.documents}
    documents += [_synthesize_entry(eligible[doc_id]) for doc_id in sorted(eligible) if doc_id not in known]
    return Catalog(schema_version=catalog.schema_version, documents=tuple(documents))



# --------------------------------------------------------------------------- #
# Vision helpers
# --------------------------------------------------------------------------- #


def _text_item(text: str) -> dict[str, Any]:
    return {"type": "input_text", "text": text}


def _image_items(images: Sequence[RenderedPageImage]) -> list[dict[str, Any]]:
    return [{"type": "input_image", "image_url": i.data_url, "detail": DEFAULT_VISION_DETAIL} for i in images]


def _validate_pull(call: Any, page_count: int) -> tuple[list[int], None] | tuple[None, str]:
    """(pages, None) for a valid `inspect_datasheet_pages` call, else (None, error message for the model)."""
    valid_range = f"Valid page numbers are integers from 1 to {page_count}."
    if getattr(call, "name", None) != INSPECT_DATASHEET_PAGES_TOOL["name"]:
        return None, f"Unknown tool {getattr(call, 'name', None)!r}. Only inspect_datasheet_pages exists. {valid_range}"
    try:
        arguments = json.loads(call.arguments)
    except (TypeError, ValueError):
        return None, f"The tool arguments are not valid JSON. Expected {{\"pages\": [int, ...]}}. {valid_range}"
    pages = arguments.get("pages") if isinstance(arguments, dict) else None
    if not isinstance(pages, list) or not pages:
        return None, f"'pages' must be a non-empty list of integers. {valid_range}"
    if any(type(page) is not int or not 1 <= page <= page_count for page in pages):  # type() excludes bool
        return None, f"Invalid page number in {pages!r}. {valid_range}"
    return pages, None


def _usage_totals(responses: Sequence[Any]) -> dict[str, int | None]:
    """Token usage summed over the API calls of one turn (unknown values are skipped, never guessed)."""
    usages = [getattr(r, "usage", None) for r in responses]
    details = [getattr(u, "input_tokens_details", None) for u in usages]
    out_details = [getattr(u, "output_tokens_details", None) for u in usages]
    return {
        "input_tokens": _sum_known(*(getattr(u, "input_tokens", None) for u in usages)),
        "output_tokens": _sum_known(*(getattr(u, "output_tokens", None) for u in usages)),
        "total_tokens": _sum_known(*(getattr(u, "total_tokens", None) for u in usages)),
        "cached_tokens": _sum_known(*(getattr(d, "cached_tokens", None) for d in details)),
        "reasoning_tokens": _sum_known(*(getattr(d, "reasoning_tokens", None) for d in out_details)),
    }


# --------------------------------------------------------------------------- #
# One turn
# --------------------------------------------------------------------------- #


def run_turn(
    state: CaseState,
    user_message: str,
    catalog: Catalog | None = None,
    client: Any = None,
    project_root: Path = PROJECT_ROOT,
    *,
    manifest: IngestionManifest | None = None,
    embed_query: Callable[[str], Sequence[float]] | None = None,
    use_embeddings: bool = True,
    top_k: int = DEFAULT_TOP_K,
    max_chunk_tokens: int = DEFAULT_MAX_TOKENS,
    rrf_k: int = DEFAULT_RRF_K,
    model: str = TRIAGE_MODEL,
    reasoning_effort: TriageEffort = "medium",
    router_model: str = ROUTER_MODEL,
    router_reasoning_effort: RouterEffort = "low",
    timeout: float = DEFAULT_TIMEOUT_SEC,
    router_timeout: float = DEFAULT_ROUTER_TIMEOUT_SEC,
    enable_vision: bool = True,
) -> V4TurnResult:
    """Run one turn. Raises CaseClosedError on a closed case, ValueError on bad arguments,
    CaseStateError on an inconsistent manifest, AgentError/AgentGroundingError/RouterError on bad
    model output; SDK errors propagate.

    `use_embeddings=False` forces BM25-only retrieval (ablation) and ignores `embed_query`. With
    `use_embeddings=True` and no `embed_query`, the query is embedded with the OpenAI client.

    `enable_vision=False` gives the text-only v4 flow (no tools, no images, no visual index). With vision
    on, a missing PDF file falls back to text-only for that turn (`vision.reason == "pdf_not_found"`); an
    ineligible document or an unsafe `source_pdf` path raises ValueError.
    """
    if state.status != "OPEN":
        raise CaseClosedError(state.status)
    if not user_message or not user_message.strip():
        raise ValueError("user_message cannot be empty.")
    if len(user_message.strip()) > MAX_USER_MESSAGE_CHARS:
        raise MessageTooLongError(len(user_message.strip()))
    if reasoning_effort not in _TRIAGE_EFFORTS:
        raise ValueError(f"reasoning_effort must be one of {_TRIAGE_EFFORTS}, got {reasoning_effort!r}.")
    if router_reasoning_effort not in _ROUTER_EFFORTS:
        raise ValueError(
            f"router_reasoning_effort must be one of {_ROUTER_EFFORTS}, got {router_reasoning_effort!r}."
        )

    run_start = time.perf_counter()
    client = client if client is not None else _default_client()
    project_root = Path(project_root)
    base_catalog = catalog if catalog is not None else load_catalog(project_root / "data" / "catalog.json")
    if manifest is None:
        manifest = load_manifest(project_root / DEFAULT_MANIFEST_RELATIVE_PATH)
    v4_catalog = build_v4_catalog(base_catalog, manifest)
    turn_number = state.turn_count + 1

    # --- route and decide the datasheet (catalog gate unchanged from v2/v3) --------------------
    context = build_router_case_context(turn_number, state.max_turns, state.sticky_safety_doc_ids)
    router_result = route_turn(
        user_message, v4_catalog, client, context,
        model=router_model, reasoning_effort=router_reasoning_effort, timeout=router_timeout,
    )
    plan = build_retrieval_plan(
        user_message, v4_catalog,
        router_doc_ids=router_result.output.selected_doc_ids,
        router_mentioned_parts=router_result.output.mentioned_parts,
    )
    choice: DatasheetChoice = decide_datasheet(state, plan, v4_catalog)

    sticky_ids = merge_ordered(state.sticky_safety_doc_ids, (d.doc_id for d in plan.safety_docs))
    rules = merge_ordered(state.cumulative_triggered_rules, plan.triggered_safety_rules)
    safety_docs = load_markdown_docs(_entries_for(sticky_ids, v4_catalog), project_root)
    playbook_docs = load_markdown_docs(plan.playbook_docs, project_root)

    loaded_ids = merge_ordered(
        [d.doc_id for d, _ in safety_docs],
        [*(d.doc_id for d, _ in playbook_docs), *([choice.entry.doc_id] if choice.entry else [])],
    )

    # --- datasheet text: Component Card + retrieved excerpts -----------------------------------
    card_text: str | None = None
    retrieval = None
    meta: V4RetrievalMeta | None = None
    if choice.entry is not None:
        ingested = manifest.get(choice.entry.doc_id)
        if ingested is None or not ingested.eligible:
            raise CaseStateError(f"The active datasheet {choice.entry.doc_id!r} is not an eligible ingested document.")
        retrieval_start = time.perf_counter()
        card_text = load_doc_card(ingested, project_root)
        effective_embedder = None
        if use_embeddings:
            effective_embedder = embed_query if embed_query is not None else make_openai_embedder(client)
        retrieval = retrieve_chunks(
            ingested, user_message.strip(), project_root,
            embed_query=effective_embedder, top_k=top_k, max_tokens=max_chunk_tokens, rrf_k=rrf_k,
        )
        retrieval_latency_ms = (time.perf_counter() - retrieval_start) * 1000
        meta = V4RetrievalMeta(
            doc_id=retrieval.doc_id,
            mode=retrieval.mode,
            chunk_ids=tuple(item.chunk.chunk_id for item in retrieval.chunks),
            chunk_count=len(retrieval.chunks),
            retrieved_approx_tokens=retrieval.total_approx_tokens,
            card_approx_tokens=ingested.card_approx_tokens,
            retrieval_latency_ms=retrieval_latency_ms,
            fallback_reason=retrieval.fallback_reason,
        )

    turn_state = build_turn_state_text(
        turn_number=turn_number,
        max_turns=state.max_turns,
        loaded_doc_ids=loaded_ids,
        resolutions=choice.resolutions,
        cumulative_rules=rules,
        datasheet_decision=choice.decision,
        previous_datasheet_doc_id=choice.previous_doc_id,
        active_datasheet_doc_id=choice.entry.doc_id if choice.entry else None,
    )

    # --- vision setup: visual index, tool and Fast-Path pages ---------------------------------
    doc_id = choice.entry.doc_id if choice.entry else None
    vision = V4VisionMeta(doc_id=doc_id, reason="disabled" if doc_id and not enable_vision else "no_datasheet")
    visual_index: DocumentVisualIndex | None = None
    pdf_path: Path | None = None
    visual_index_text: str | None = None
    fast_path_images: tuple[RenderedPageImage, ...] = ()
    tools: list[dict[str, Any]] | None = None
    if doc_id is not None and enable_vision:
        try:
            pdf_path = resolve_pdf_path(doc_id, manifest, project_root)
            visual_index = build_visual_index(doc_id, pdf_path)
        except FileNotFoundError:  # synthetic/offline setups without the PDF; ValueError still propagates
            vision = V4VisionMeta(doc_id=doc_id, reason="pdf_not_found")
        else:
            vision = V4VisionMeta(doc_id=doc_id, reason="no_visual_pages")
    if visual_index is not None and pdf_path is not None and visual_index.entries:
        vision = V4VisionMeta(doc_id=doc_id)  # active; updated below if pages are shown
        tools = [INSPECT_DATASHEET_PAGES_TOOL]  # passed on every turn with a visual index: stable prefix
        visual_index_text = visual_index.format_for_prompt()
        fast_path_pages = select_fast_path_pages(user_message, visual_index)
        if fast_path_pages:
            render_start = time.perf_counter()
            fast_path_images = render_pdf_pages(
                doc_id, pdf_path, fast_path_pages, dpi=DEFAULT_VISION_DPI, max_pages=MAX_VISION_PAGES_PER_TURN
            )
            vision = V4VisionMeta(
                triggered=True, trigger_mode="fast_path", doc_id=doc_id,
                requested_pages=fast_path_pages, rendered_pages=tuple(i.page for i in fast_path_images),
                dpi=DEFAULT_VISION_DPI, detail=DEFAULT_VISION_DETAIL,
                total_png_bytes=sum(i.png_bytes_len for i in fast_path_images),
                render_latency_ms=(time.perf_counter() - render_start) * 1000,
            )

    request: dict[str, Any] = {
        "model": model,
        "instructions": build_v4_instructions(),
        "input": build_v4_turn_input(
            safety_docs=safety_docs,
            datasheet_entry=choice.entry,
            datasheet_card=card_text,
            excerpts=retrieval,
            history_messages=render_v4_history_messages(state.turns),
            playbook_docs=playbook_docs,
            turn_state=turn_state,
            user_message=user_message,
            visual_index_text=visual_index_text,
            fast_path_images=fast_path_images,
        ),
        "text_format": ModelTriageOutput,
        "reasoning": {"effort": reasoning_effort},
        "prompt_cache_key": state.case_id,
        "timeout": timeout,
    }
    if tools is not None:
        request.update(
            tools=tools, parallel_tool_calls=False, tool_choice="none" if fast_path_images else "auto"
        )

    # --- Round 1 ---------------------------------------------------------------------------------
    call_start = time.perf_counter()
    try:
        response = client.responses.parse(**request)
    finally:
        triage_latency_ms = (time.perf_counter() - call_start) * 1000
    responses = [response]

    # A function_call is checked BEFORE output_parsed: a tool-calling round has no parsed output.
    pulls = [item for item in (getattr(response, "output", None) or []) if getattr(item, "type", None) == "function_call"]
    if pulls and tools is not None and not fast_path_images and visual_index is not None and pdf_path is not None:
        pages, problem = _validate_pull(pulls[0], visual_index.page_count)
        if pages is not None:
            render_start = time.perf_counter()
            pulled = render_pdf_pages(
                doc_id, pdf_path, pages, dpi=DEFAULT_VISION_DPI, max_pages=MAX_VISION_PAGES_PER_TURN
            )
            vision = V4VisionMeta(
                triggered=True, trigger_mode="tool_pull", doc_id=doc_id,
                requested_pages=tuple(pages), rendered_pages=tuple(i.page for i in pulled),
                dpi=DEFAULT_VISION_DPI, detail=DEFAULT_VISION_DETAIL,
                total_png_bytes=sum(i.png_bytes_len for i in pulled),
                render_latency_ms=(time.perf_counter() - render_start) * 1000,
            )
            shown = ", ".join(str(i.page) for i in pulled)
            first_output = [
                _text_item(f"Rendered page(s) {shown} of {doc_id}. Values read from curves are approximate."),
                *_image_items(pulled),
            ]
        else:
            vision = V4VisionMeta(doc_id=doc_id, reason=f"invalid_tool_call: {problem}")
            first_output = [_text_item(f"inspect_datasheet_pages failed: {problem} No image is available.")]
        outputs: list[dict[str, Any]] = [
            {"type": "function_call_output", "call_id": pulls[0].call_id, "output": first_output}
        ]
        for extra in pulls[1:]:  # every call_id needs an output; only one pull per turn is served
            outputs.append(
                {
                    "type": "function_call_output",
                    "call_id": extra.call_id,
                    "output": [_text_item("Only one inspect_datasheet_pages call per turn is served.")],
                }
            )

        # --- Round 2: the answer, tools off --------------------------------------------------------
        round_two_start = time.perf_counter()
        try:
            response = client.responses.parse(
                model=model,
                instructions=request["instructions"],
                previous_response_id=responses[0].id,
                input=outputs,
                tools=tools,
                tool_choice="none",
                text_format=ModelTriageOutput,
                reasoning={"effort": reasoning_effort},
                prompt_cache_key=state.case_id,
                timeout=timeout,
            )
        finally:
            triage_latency_ms += (time.perf_counter() - round_two_start) * 1000
        responses.append(response)

    parsed = getattr(response, "output_parsed", None)
    if parsed is None:
        raise AgentError(f"Triage model returned no parsed output ({failure_detail(response)}).")
    verify_model_grounding(parsed, loaded_ids)

    envelope = {"part_resolutions": list(choice.resolutions), "loaded_doc_ids": loaded_ids}
    payload = parsed.result
    outcome: TriageResult | OutOfScopeResult
    if isinstance(payload, TriagePayload):
        outcome = TriageResult(payload=payload, **envelope)
    else:
        outcome = OutOfScopeResult(payload=payload, **envelope)

    usage = _usage_totals(responses)
    total_tokens = usage["total_tokens"]
    attachment = CatalogDatasheetRef(doc_id=choice.entry.doc_id) if choice.entry else None
    record = TurnRecord(
        turn_number=turn_number,
        user_message=user_message.strip(),
        outcome=outcome,
        router_selected_doc_ids=list(router_result.output.selected_doc_ids),
        router_mentioned_parts=list(router_result.output.mentioned_parts),
        loaded_doc_ids=loaded_ids,
        attachment=attachment,
        datasheet_decision=choice.decision,
        triggered_safety_rules=list(plan.triggered_safety_rules),
        file_id=None,  # v4 never attaches a PDF
        file_refresh_retried=False,
        model=model,
        reasoning_effort=reasoning_effort,
        router_model=router_model,
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        total_tokens=total_tokens,
        router_total_tokens=router_result.total_tokens,
        combined_total_tokens=_sum_known(router_result.total_tokens, total_tokens),
        cached_tokens=usage["cached_tokens"],
        triage_latency_ms=triage_latency_ms,
        total_latency_ms=(time.perf_counter() - run_start) * 1000,
        router_input_tokens=router_result.input_tokens,
        router_output_tokens=router_result.output_tokens,
        reasoning_tokens=usage["reasoning_tokens"],
    )

    turns = [*state.turns, record]
    new_state = CaseState(
        case_id=state.case_id,
        max_turns=state.max_turns,
        status=status_for(turns, state.max_turns),
        turns=turns,
        active_attachment=attachment,
        active_part_resolution=active_resolution_for(choice, state),
        sticky_safety_doc_ids=sticky_ids,
        cumulative_triggered_rules=rules,
    )
    return V4TurnResult(state=new_state, record=record, retrieval=meta, vision=vision)
