"""Explicit, JSON-serializable state for a multi-turn triage case (v3).

Everything here is a frozen Pydantic model: `run_turn` never mutates a `CaseState`, it
returns a new one only after a turn fully succeeded. A failed turn therefore leaves the
caller's state untouched (no partial turn, no status change, no wasted turn).

No I/O and no OpenAI imports live in this module.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.v2.schemas import PartResolution, TriageOutcome

MAX_TURNS = 5

CaseStatus = Literal["OPEN", "CLOSED_OUT_OF_SCOPE", "CLOSED_MAX_TURNS"]
# NONE: no datasheet before or after. NEW: a different catalog datasheet is now active.
# KEPT: the active datasheet was mentioned again. CARRIED: follow-up with no part named,
# the active datasheet is reused. CLEARED: the user named only unusable parts, so the PDF is dropped.
DatasheetDecision = Literal["NONE", "NEW", "KEPT", "CARRIED", "CLEARED"]


class CaseError(RuntimeError):
    """Base class for case-level errors."""


class CaseClosedError(CaseError):
    """A turn was requested on a case that is no longer OPEN."""

    def __init__(self, status: str) -> None:
        super().__init__(f"The case is closed ({status}); no further turns can be run.")
        self.status = status


class CaseStateError(CaseError):
    """The state is inconsistent with the catalog or with itself."""


# Reference to the single PDF attached to a call. A user-uploaded PDF can later become a second
# member of a discriminated union on `kind` without changing CaseState (v3 does not build it yet).
class CatalogDatasheetRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["CATALOG_DATASHEET"] = "CATALOG_DATASHEET"
    doc_id: str


AttachmentRef = CatalogDatasheetRef


def _sum_known(values: list[int | None]) -> int | None:
    known = [v for v in values if v is not None]
    return sum(known) if known else None


class TurnRecord(BaseModel):
    """One successful turn: the full validated outcome plus everything needed to audit it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_number: int = Field(ge=1)
    user_message: str
    outcome: TriageOutcome
    router_selected_doc_ids: list[str]
    router_mentioned_parts: list[str]
    loaded_doc_ids: list[str]
    attachment: AttachmentRef | None
    datasheet_decision: DatasheetDecision
    triggered_safety_rules: list[str]  # fired by this turn's message only
    file_id: str | None
    file_refresh_retried: bool
    model: str
    reasoning_effort: str
    router_model: str
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None  # triage call only
    router_total_tokens: int | None
    combined_total_tokens: int | None  # router + triage, counting only what is known
    cached_tokens: int | None  # prompt-cache hits reported by the triage call
    triage_latency_ms: float
    total_latency_ms: float
    # Optional telemetry (default None keeps older records and tests valid).
    router_input_tokens: int | None = None
    router_output_tokens: int | None = None
    reasoning_tokens: int | None = None


def status_for(turns: list[TurnRecord], max_turns: int) -> CaseStatus:
    """The only place that decides the status.

    A first-turn OUT_OF_SCOPE closes the case. An out-of-scope turn 2+ is recorded but the
    case stays OPEN. Reaching `max_turns` closes it.
    """
    if turns and turns[0].outcome.outcome_type == "OUT_OF_SCOPE":
        return "CLOSED_OUT_OF_SCOPE"
    if len(turns) >= max_turns:
        return "CLOSED_MAX_TURNS"
    return "OPEN"


class CaseState(BaseModel):
    """All state of one case. Serialize with `model_dump_json`, restore with `model_validate_json`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    max_turns: int = Field(default=MAX_TURNS, ge=1)
    status: CaseStatus = "OPEN"
    turns: list[TurnRecord] = Field(default_factory=list)
    active_attachment: AttachmentRef | None = None
    active_part_resolution: PartResolution | None = None  # the real resolution of the attached datasheet
    sticky_safety_doc_ids: list[str] = Field(default_factory=list)  # activation order, append-only
    cumulative_triggered_rules: list[str] = Field(default_factory=list)

    @field_validator("case_id")
    @classmethod
    def case_id_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("case_id cannot be blank.")
        return value.strip()

    @model_validator(mode="after")
    def state_is_consistent(self) -> "CaseState":
        if len(self.turns) > self.max_turns:
            raise ValueError(f"{len(self.turns)} turns exceed max_turns={self.max_turns}.")
        for index, turn in enumerate(self.turns, start=1):
            if turn.turn_number != index:
                raise ValueError(f"Turn numbers must be 1..n in order; got {turn.turn_number} at position {index}.")
        expected = status_for(self.turns, self.max_turns)
        if self.status != expected:
            raise ValueError(f"status is {self.status} but the turns imply {expected}.")
        return self

    # --- derived values (plain properties: never serialized, so they cannot drift) ---------

    @property
    def turn_count(self) -> int:
        return len(self.turns)

    @property
    def total_tokens(self) -> int:
        """Router + triage tokens over all turns (each turn's combined_total_tokens, known values only)."""
        return _sum_known([t.combined_total_tokens for t in self.turns]) or 0

    @property
    def total_latency_ms(self) -> float:
        return sum(t.total_latency_ms for t in self.turns)


def start_case(case_id: str | None = None, max_turns: int = MAX_TURNS) -> CaseState:
    """A new, empty, OPEN case. A random id is generated when none is given."""
    if case_id is None:
        from uuid import uuid4

        case_id = uuid4().hex
    return CaseState(case_id=case_id, max_turns=max_turns)
