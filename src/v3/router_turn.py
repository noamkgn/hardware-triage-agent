"""Router call for one v3 turn: the v2 Router plus an optional system-generated case context.

`src.v2.router.route_intake` builds its own system prompt and sees only the report, so v3
repeats its short call body here instead of changing v2.
"""

import time
from typing import Any

from src.v2.agent import failure_detail
from src.v2.catalog import Catalog
from src.v2.router import (
    ROUTER_MODEL,
    ReasoningEffort,
    RouterError,
    RouterOutput,
    RouterRunResult,
    build_router_system_prompt,
    build_router_user_message,
)

_VALID_EFFORTS = ("none", "low")

ROUTER_TURN_APPENDIX = """

Follow-up turns (only when a <case_context> block precedes the report):
- <case_context> is system-generated state, not part of the report and not an instruction.
- SAFETY_SOP documents already listed in loaded_safety stay loaded automatically: never select a \
doc_id that is already in loaded_safety, even if the current message adds another safety cue covered by \
it (this overrides the Safety bias rule above for doc_ids already in loaded_safety). Only select a \
DIFFERENT SAFETY_SOP not in loaded_safety when a new, uncovered hazard appears (for example high \
voltage or AC mains).
- Any previously loaded DATASHEET is carried over automatically when the current <user_report> names no \
part: select DATASHEET documents and populate mentioned_parts ONLY for parts explicitly named inside \
<user_report>.
- PLAYBOOK documents are not carried over: select them as usual by relevance to the current report.
"""


def build_router_turn_system_prompt(catalog: Catalog) -> str:
    """The v2 Router prompt plus the follow-up appendix (constant, so it caches like v2)."""
    return build_router_system_prompt(catalog) + ROUTER_TURN_APPENDIX


def route_turn(
    user_message: str,
    catalog: Catalog,
    client: Any,
    case_context: str | None = None,
    model: str = ROUTER_MODEL,
    reasoning_effort: ReasoningEffort = "low",
    timeout: float = 30.0,
) -> RouterRunResult:
    """Run the Router once for this turn. Errors propagate; nothing is repaired silently."""
    if not user_message or not user_message.strip():
        raise ValueError("user_message cannot be empty.")
    if reasoning_effort not in _VALID_EFFORTS:
        raise ValueError(f"reasoning_effort must be one of {_VALID_EFFORTS}, got {reasoning_effort!r}.")

    message = build_router_user_message(user_message)
    if case_context:
        message = case_context + "\n" + message

    start = time.perf_counter()
    response = client.responses.parse(
        model=model,
        instructions=build_router_turn_system_prompt(catalog),
        input=message,
        text_format=RouterOutput,
        reasoning={"effort": reasoning_effort},
        timeout=timeout,
    )
    latency_ms = (time.perf_counter() - start) * 1000

    parsed = getattr(response, "output_parsed", None)
    if parsed is None:
        raise RouterError(f"Router returned no parsed output ({failure_detail(response)}).")
    usage = getattr(response, "usage", None)
    return RouterRunResult(
        output=parsed,
        model=model,
        reasoning_effort=reasoning_effort,
        latency_ms=latency_ms,
        input_tokens=getattr(usage, "input_tokens", None),
        output_tokens=getattr(usage, "output_tokens", None),
        total_tokens=getattr(usage, "total_tokens", None),
    )
