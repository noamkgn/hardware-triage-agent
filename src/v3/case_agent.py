"""Multi-turn orchestrator for v3: `run_turn` advances a `CaseState` by one grounded turn.

Per turn: Router (with a short system-generated case context on turn 2+) -> v2
`build_retrieval_plan` (catalog gate) -> datasheet carry-over decision -> sticky safety
SOPs -> one Responses API call with a cache-friendly input -> grounding check -> v2 envelope.

`run_turn` never mutates the state it is given. A new `CaseState` is built only after every
step succeeded, so any exception leaves the caller's state exactly as it was and no turn is
consumed. Nothing is repaired silently (no ValidationOverride is created, as in v2).
"""

import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from src.v2.agent import (
    DEFAULT_FILE_TIMEOUT_SEC,
    DEFAULT_MAX_RETRIES,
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
from src.v2.file_cache import FileCacheResult, OpenAIFileCache, is_missing_file_error
from src.v2.router import ROUTER_MODEL
from src.v2.schemas import (
    ModelTriageOutput,
    OutOfScopeResult,
    TriagePayload,
    TriageResult,
)
from src.v3.carry_over import DatasheetChoice, active_resolution_for, decide_datasheet, merge_ordered
from src.v3.case_state import (
    CaseClosedError,
    CaseState,
    CaseStateError,
    CatalogDatasheetRef,
    TurnRecord,
    status_for,
)
from src.v3.history import build_router_case_context, render_case_history
from src.v3.prompts import build_turn_input, build_turn_state_text, build_v3_instructions
from src.v3.router_turn import route_turn

_TRIAGE_EFFORTS = ("low", "medium", "high")
_ROUTER_EFFORTS = ("none", "low")


# Longest accepted user message (after stripping). Longer input is rejected, never truncated.
MAX_USER_MESSAGE_CHARS = 4000


class MessageTooLongError(ValueError):
    """The user message exceeds MAX_USER_MESSAGE_CHARS. Raised before any API call."""

    def __init__(self, length: int) -> None:
        self.length = length
        super().__init__(
            f"The message is {length} characters long; the limit is {MAX_USER_MESSAGE_CHARS}. "
            "Shorten it and send it again."
        )


class TurnResult(BaseModel):
    """The new state and the record of the turn that produced it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    state: CaseState
    record: TurnRecord


def _default_client() -> Any:
    from openai import OpenAI

    from src.config import OPENAI_API_KEY

    return OpenAI(api_key=OPENAI_API_KEY, max_retries=DEFAULT_MAX_RETRIES)


def _sum_known(*values: int | None) -> int | None:
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def _entries_for(doc_ids: list[str], catalog: Catalog) -> list[CatalogEntry]:
    entries: list[CatalogEntry] = []
    for doc_id in doc_ids:
        entry = catalog.get(doc_id)
        if entry is None:
            raise CaseStateError(f"Sticky safety document {doc_id!r} is not in the catalog.")
        entries.append(entry)
    return entries


def run_turn(
    state: CaseState,
    user_message: str,
    catalog: Catalog | None = None,
    client: Any = None,
    file_cache: OpenAIFileCache | None = None,
    project_root: Path = PROJECT_ROOT,
    *,
    model: str = TRIAGE_MODEL,
    reasoning_effort: TriageEffort = "medium",
    router_model: str = ROUTER_MODEL,
    router_reasoning_effort: RouterEffort = "low",
    timeout: float = DEFAULT_TIMEOUT_SEC,
    router_timeout: float = DEFAULT_ROUTER_TIMEOUT_SEC,
    file_timeout: float = DEFAULT_FILE_TIMEOUT_SEC,
) -> TurnResult:
    """Run one turn. Raises CaseClosedError on a closed case, ValueError on bad arguments,
    AgentError/AgentGroundingError/RouterError on bad model output; SDK errors propagate."""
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
    if catalog is None:
        catalog = load_catalog(project_root / "data" / "catalog.json")
    turn_number = state.turn_count + 1

    # --- route and retrieve (catalog gate unchanged from v2) -----------------------------------
    context = build_router_case_context(turn_number, state.max_turns, state.sticky_safety_doc_ids)
    router_result = route_turn(
        user_message, catalog, client, context,
        model=router_model, reasoning_effort=router_reasoning_effort, timeout=router_timeout,
    )
    plan = build_retrieval_plan(
        user_message, catalog,
        router_doc_ids=router_result.output.selected_doc_ids,
        router_mentioned_parts=router_result.output.mentioned_parts,
    )
    choice: DatasheetChoice = decide_datasheet(state, plan, catalog)

    # Sticky safety: earlier SOPs stay, new ones are appended. Never removed, never invented.
    sticky_ids = merge_ordered(state.sticky_safety_doc_ids, (d.doc_id for d in plan.safety_docs))
    rules = merge_ordered(state.cumulative_triggered_rules, plan.triggered_safety_rules)
    safety_docs = load_markdown_docs(_entries_for(sticky_ids, catalog), project_root)
    playbook_docs = load_markdown_docs(plan.playbook_docs, project_root)

    loaded_ids = merge_ordered(
        [d.doc_id for d, _ in safety_docs],
        [*(d.doc_id for d, _ in playbook_docs), *([choice.entry.doc_id] if choice.entry else [])],
    )

    file_result: FileCacheResult | None = None
    if choice.entry is not None:
        if file_cache is None:
            file_cache = OpenAIFileCache(repo_root=project_root)
        file_result = file_cache.get_or_upload(choice.entry, client, timeout=file_timeout)

    instructions = build_v3_instructions()
    history = render_case_history(state.turns)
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

    def call(file_id: str | None) -> Any:
        return client.responses.parse(
            model=model,
            instructions=instructions,
            input=build_turn_input(
                safety_docs=safety_docs,
                datasheet_entry=choice.entry,
                datasheet_file_id=file_id,
                history=history,
                playbook_docs=playbook_docs,
                turn_state=turn_state,
                user_message=user_message,
            ),
            text_format=ModelTriageOutput,
            reasoning={"effort": reasoning_effort},
            prompt_cache_key=state.case_id,
            timeout=timeout,
        )

    triage_latency_ms = 0.0
    refreshed = False
    attached_id = file_result.file_id if file_result else None
    while True:
        call_start = time.perf_counter()
        try:
            response = call(attached_id)
        except Exception as exc:
            triage_latency_ms += (time.perf_counter() - call_start) * 1000
            # One bounded recovery: only for a missing uploaded file, only once.
            if refreshed or attached_id is None or not is_missing_file_error(exc, file_id=attached_id):
                raise
            file_result = file_cache.get_or_upload(  # type: ignore[union-attr]  # set whenever a file is attached
                choice.entry, client, force_refresh=True, timeout=file_timeout
            )
            attached_id = file_result.file_id
            refreshed = True
            continue
        triage_latency_ms += (time.perf_counter() - call_start) * 1000
        break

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

    usage = getattr(response, "usage", None)
    details = getattr(usage, "input_tokens_details", None)
    total_tokens = getattr(usage, "total_tokens", None)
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
        file_id=file_result.file_id if file_result else None,
        file_refresh_retried=refreshed,
        model=model,
        reasoning_effort=reasoning_effort,
        router_model=router_model,
        input_tokens=getattr(usage, "input_tokens", None),
        output_tokens=getattr(usage, "output_tokens", None),
        total_tokens=total_tokens,
        router_total_tokens=router_result.total_tokens,
        combined_total_tokens=_sum_known(router_result.total_tokens, total_tokens),
        cached_tokens=getattr(details, "cached_tokens", None),
        triage_latency_ms=triage_latency_ms,
        total_latency_ms=(time.perf_counter() - run_start) * 1000,
        router_input_tokens=router_result.input_tokens,
        router_output_tokens=router_result.output_tokens,
        reasoning_tokens=getattr(getattr(usage, "output_tokens_details", None), "reasoning_tokens", None),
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
    return TurnResult(state=new_state, record=record)
