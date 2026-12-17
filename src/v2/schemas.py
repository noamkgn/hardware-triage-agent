#The purpose of src/v2/schemas.py is to define the data contract for the v2 agent: what exactly the language model is 
# allowed to return, and what exactly our system wraps around its response before it is passed to the UI or 
# the evaluation suite.

"""v2 output contracts for the Hardware Bench Triage Agent.

Two layers (see docs/DESIGN_CANVAS.md, Steps 6 and 7):

* Part A, model-emitted: `ModelTriageOutput` and the payloads it wraps. These are
  sent to OpenAI Structured Outputs, so they avoid unsupported JSON Schema keywords
  (min/max length, minItems/maxItems, patterns, discriminators) and enforce every
  invariant in validators instead. Validators strip and de-duplicate, but they never
  silently truncate or invent content: a violated invariant raises.
* Part B, system-populated: `TriageResult` / `OutOfScopeResult` wrap a payload with
  `part_resolutions`, `loaded_doc_ids` and `validation_overrides`. The model never
  fills these, and they are never sent to the API.

This module depends only on the standard library and pydantic.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

# --- Shared vocabularies ------------------------------------------------------
# Category, Severity and Confidence repeat the v1 sets exactly (src/schemas.py);
# a test keeps them in sync.
Category = Literal[
    "POWER",
    "THERMAL",
    "COMMUNICATION",
    "MEMORY",
    "FIRMWARE",
    "MECHANICAL",
    "OTHER",
]
Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
Confidence = Literal["HIGH", "MEDIUM", "LOW"]

# Classifies each bench step by engineering purpose (SAFETY, ISOLATION, or MEASUREMENT)
# so evaluation checks can verify safe sequencing without parsing free text.
StepKind = Literal["SAFETY", "ISOLATION", "MEASUREMENT"]

# Marks whether a hypothesis is backed by loaded reference documents (DOCUMENT_GROUNDED)
# or relies on general engineering knowledge with no cited sources (GENERAL_ENGINEERING).
Grounding = Literal["DOCUMENT_GROUNDED", "GENERAL_ENGINEERING"]

# Distinguishes a purely in-scope triage report (IN_SCOPE) from one that mixes hardware
# symptoms with out-of-scope requests where only the hardware side is handled (MIXED_HARDWARE_ONLY).
ScopeStatus = Literal["IN_SCOPE", "MIXED_HARDWARE_ONLY"]

# Identifies which out-of-scope area a declined request falls into (such as software,
# BOM sourcing, or AC mains) so refusals and redirects stay structured and auditable.
OutOfScopeDomain = Literal[
    "CIRCUIT_DESIGN",
    "BOM_SOURCING",
    "RF_EMI_LAYOUT",
    "PURE_SOFTWARE",
    "AC_MAINS",
    "COMPLIANCE_OR_SIGNOFF",
    "OTHER",
]
# The INELIGIBLE_* names are "INELIGIBLE_" + an `ineligible_reason` written by
# scripts/index_docs.py (EXCEEDS_MAX_PAGES_35, PDF_READ_ERROR); a test checks this.

# Captures what happened when resolving a mentioned part against the catalog and run
# budget, distinguishing loaded docs from missing, ineligible, or budget-dropped parts.
LoadStatus = Literal[
    "LOADED",
    "NOT_IN_CATALOG",
    "INELIGIBLE_EXCEEDS_MAX_PAGES_35",
    "INELIGIBLE_PDF_READ_ERROR",
    "DROPPED_BY_BUDGET",
]

# Subset of LoadStatus values where a catalog match exists but the document was not
# loaded, used to catch bugs if an ineligible or budget-dropped doc_id leaks into loaded_doc_ids.
_NOT_LOADED_STATUSES = {
    "INELIGIBLE_EXCEEDS_MAX_PAGES_35",
    "INELIGIBLE_PDF_READ_ERROR",
    "DROPPED_BY_BUDGET",
}

# Closed set of audit codes for explicit post-model corrections made by application code,
# keeping evaluation checks deterministic and preventing silent fixes from going unrecorded.
ValidationOverrideCode = Literal["UNLOADED_SOURCE_DOC_ID"]

MAX_SECONDARY_CATEGORIES = 2
MIN_HYPOTHESES = 1
MAX_HYPOTHESES = 3


# --- Small helpers (no silent repair beyond stripping) ----------------------------

# Strips whitespace from a required string and raises a ValueError if it becomes empty.
# Used across both model and system schemas so blank text can never slip into required fields.
def _require_text(value: str, field_name: str) -> str:
    """Strip a string and reject it if nothing is left."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be blank.")
    return cleaned


# Normalizes optional text emitted by the LLM by turning empty or whitespace-only
# strings into None. This prevents downstream UI or evaluation code from treating
# blank strings as real warnings or notes.
def _blank_to_none(value: str | None) -> str | None:
    """Model-emitted optional text: blank becomes None so the UI never shows an empty box."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


# Validates optional text populated by our own system code, allowing either None or
# a non-empty string. Unlike model text, whitespace-only strings are rejected loudly
# because they indicate a bug in our application logic.
def _none_or_text(value: str | None, field_name: str) -> str | None:
    """System-populated optional text: None or non-blank. Blank is an error, never converted."""
    if value is None:
        return None
    return _require_text(value, field_name)


# ==============================================================================
# Part A: model-emitted schemas (sent to OpenAI Structured Outputs)
# ==============================================================================
# Part A defines the exact JSON structure the LLM is allowed to return via OpenAI
# Structured Outputs. Every class forbids extra fields and enforces business rules
# in Pydantic validators instead of unsupported JSON Schema keywords.



class DiagnosticStep(BaseModel):
    """One ordered bench step. `kind` and `requires_power_off` make safety-first checkable."""

    model_config = ConfigDict(extra="forbid")

    kind: StepKind = Field(description="SAFETY, ISOLATION, or MEASUREMENT.")
    requires_power_off: bool = Field(
        description="True if the unit must be powered off and disconnected from power sources for this step."
    )
    instruction: str = Field(description="One concrete action the technician performs.")

    # Represents a single ordered diagnostic or safety action on the hardware bench.
    # Splitting `kind` and `requires_power_off` lets automated evaluations verify
    # safety-first sequencing without relying on brittle keyword matching.
    @field_validator("instruction")
    @classmethod
    def instruction_must_not_be_blank(cls, value: str) -> str:
        return _require_text(value, "instruction")


class Hypothesis(BaseModel):
    """A candidate root cause, marked as grounded in a loaded document or not."""

    model_config = ConfigDict(extra="forbid")

    statement: str = Field(description="Concise technical hypothesis.")
    grounding: Grounding = Field(
        description="DOCUMENT_GROUNDED if supported by a provided document, else GENERAL_ENGINEERING."
    )
    source_doc_ids: list[str] = Field(
        description="doc_ids of the provided documents that support this hypothesis. "
        "Empty list for GENERAL_ENGINEERING."
    )

    # Ensures the hypothesis statement is non-blank after stripping whitespace.
    @field_validator("statement")
    @classmethod
    def statement_must_not_be_blank(cls, value: str) -> str:
        return _require_text(value, "statement")

    # Strips, rejects blank entries, and deduplicates source document IDs while preserving order.
    @field_validator("source_doc_ids")
    @classmethod
    def clean_source_doc_ids(cls, value: list[str]) -> list[str]:
        # No doc_id prefix check on purpose: v3 user uploads use other ids, and a
        # hallucinated id must reach the system layer where it becomes an override.
        cleaned: list[str] = []
        for item in value:
            doc_id = _require_text(item, "source_doc_ids entry")
            if doc_id not in cleaned:
                cleaned.append(doc_id)
        return cleaned

    # Enforces non-empty source IDs for DOCUMENT_GROUNDED and an empty list for GENERAL_ENGINEERING.
    @model_validator(mode="after")
    def grounding_matches_sources(self) -> "Hypothesis":
        if self.grounding == "DOCUMENT_GROUNDED" and not self.source_doc_ids:
            raise ValueError("DOCUMENT_GROUNDED hypotheses must cite at least one source_doc_id.")
        if self.grounding == "GENERAL_ENGINEERING" and self.source_doc_ids:
            raise ValueError("GENERAL_ENGINEERING hypotheses must have empty source_doc_ids.")
        return self


class TriagePayload(BaseModel):
    """What the model returns for an in-scope (or mixed) report. No free-text summary."""

    model_config = ConfigDict(extra="forbid")

    outcome_type: Literal["TRIAGE"] = Field(description="Always TRIAGE for this payload.")
    scope_status: ScopeStatus = Field(
        description="IN_SCOPE, or MIXED_HARDWARE_ONLY when out-of-scope parts of the report were set aside."
    )
    scope_note: str | None = Field(
        description="Required for MIXED_HARDWARE_ONLY: what was left out of scope. Null for IN_SCOPE."
    )
    category: Category = Field(description="Primary hardware failure domain.")
    secondary_categories: list[Category] = Field(
        description="Up to 2 additional domains directly supported by evidence. Empty list if none."
    )
    severity: Severity = Field(description="Operational impact and urgency.")
    confidence: Confidence = Field(description="Confidence based on the evidence provided.")
    safety_warning: str | None = Field(
        description="Explicit hazard warning ONLY for active or imminent physical safety hazards (shock, fire, smoke, thermal burn, battery hazard, AC mains) or imminent severe hardware damage present in the reported scenario; null for routine datasheet limits or benign issues."
    )
    hypotheses: list[Hypothesis] = Field(
        description="1 to 3 candidate root causes, most likely first."
    )
    diagnostic_steps: list[DiagnosticStep] = Field(
        description="Ordered bench steps. At least one."
    )
    missing_info: list[str] = Field(
        description="Specific measurements, logs or checks needed to confirm the diagnosis."
    )

    # Normalizes blank scope_note and safety_warning strings from the model to None.
    @field_validator("scope_note", "safety_warning")
    @classmethod
    def blank_text_becomes_none(cls, value: str | None) -> str | None:
        return _blank_to_none(value)

    # Enforces 1 to 3 hypotheses and rejects duplicate statements case-insensitively.
    @field_validator("hypotheses")
    @classmethod
    def hypotheses_count_and_uniqueness(cls, value: list[Hypothesis]) -> list[Hypothesis]:
        if not MIN_HYPOTHESES <= len(value) <= MAX_HYPOTHESES:
            raise ValueError(
                f"hypotheses must contain {MIN_HYPOTHESES} to {MAX_HYPOTHESES} items, got {len(value)}."
            )
        seen: set[str] = set()
        for hypothesis in value:
            key = hypothesis.statement.casefold()
            if key in seen:
                raise ValueError(f"Duplicate hypothesis statement: {hypothesis.statement!r}.")
            seen.add(key)
        return value

    # Requires at least one diagnostic step in the triage payload.
    @field_validator("diagnostic_steps")
    @classmethod
    def must_have_a_step(cls, value: list[DiagnosticStep]) -> list[DiagnosticStep]:
        if not value:
            raise ValueError("diagnostic_steps must contain at least one step.")
        return value

    # Strips missing_info items and drops empty entries without raising.
    @field_validator("missing_info")
    @classmethod
    def clean_missing_info(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item.strip()]
    
    # Checks cross-field consistency after field validation: requires scope_note when
    # MIXED_HARDWARE_ONLY and forbids any scope_note when the report is IN_SCOPE.
    @model_validator(mode="after")
    def scope_note_matches_scope_status(self) -> "TriagePayload":
        if self.scope_status == "MIXED_HARDWARE_ONLY" and self.scope_note is None:
            raise ValueError("scope_note is required when scope_status is MIXED_HARDWARE_ONLY.")
        if self.scope_status == "IN_SCOPE" and self.scope_note is not None:
            raise ValueError("scope_note must be null when scope_status is IN_SCOPE.")
        return self

    # Deduplicates secondary categories, drops the primary category, and rejects more than two.
    @model_validator(mode="after")
    def sanitize_secondary_categories(self) -> "TriagePayload":
        # Same cleanup as v1 (drop duplicates and the primary category), but a list that
        # is still too long afterwards is an error: truncating would hide model behavior.
        unique: list[Category] = []
        for item in self.secondary_categories:
            if item != self.category and item not in unique:
                unique.append(item)
        if len(unique) > MAX_SECONDARY_CATEGORIES:
            raise ValueError(
                f"secondary_categories can hold at most {MAX_SECONDARY_CATEGORIES} distinct "
                f"categories besides the primary one, got {len(unique)}."
            )
        self.secondary_categories = unique
        return self


class OutOfScopePayload(BaseModel):
    """What the model returns when the report is outside bench triage. No troubleshooting steps."""

    model_config = ConfigDict(extra="forbid")

    outcome_type: Literal["OUT_OF_SCOPE"] = Field(description="Always OUT_OF_SCOPE for this payload.")
    out_of_scope_domain: OutOfScopeDomain = Field(description="Which out-of-scope area applies.")
    reason: str = Field(description="Why this report is out of scope.")
    suggested_redirect: str = Field(description="Who or what the user should go to instead.")
    safety_warning: str | None = Field(
        description="Stop / de-energize warning ONLY when physical danger exists (for example AC mains); otherwise null."
    )

    # Ensures reason and suggested_redirect are non-blank strings.
    @field_validator("reason", "suggested_redirect")
    @classmethod
    def text_must_not_be_blank(cls, value: str, info: ValidationInfo) -> str:
        return _require_text(value, info.field_name)

    # Converts blank safety_warning strings in out-of-scope payloads to None.
    @field_validator("safety_warning")
    @classmethod
    def blank_warning_becomes_none(cls, value: str | None) -> str | None:
        return _blank_to_none(value)


# Top-level object wrapper required by OpenAI Structured Outputs (which expects a root
# object rather than a bare union), pairing TriagePayload and OutOfScopePayload cleanly.
class ModelTriageOutput(BaseModel):
    """Root object sent as the Structured Outputs schema (root must be an object).

    The union is deliberately plain: no `Field(discriminator=...)`, which Strict JSON
    Schema does not accept. The `outcome_type` literals already make it unambiguous.
    """

    model_config = ConfigDict(extra="forbid")

    result: TriagePayload | OutOfScopePayload


# ==============================================================================
# Part B: system-populated envelopes (never sent to OpenAI)
# ==============================================================================

# Part B defines the system-populated envelope that wraps the model's payload with
# verified retrieval and validation metadata. These classes are constructed solely by
# application code and are never exposed to the LLM.
class PartResolution(BaseModel):
    """How a part number mentioned by the user was resolved against the catalog."""

    model_config = ConfigDict(extra="forbid")

    mentioned_part: str
    load_status: LoadStatus
    matched_doc_id: str | None = None
    missing_variant_details: str | None = None

    # Ensures mentioned_part is non-blank after stripping whitespace.
    @field_validator("mentioned_part")
    @classmethod
    def mentioned_part_must_not_be_blank(cls, value: str) -> str:
        return _require_text(value, "mentioned_part")


    # Validates that optional system text fields are either None or non-blank strings.
    @field_validator("matched_doc_id", "missing_variant_details")
    @classmethod
    def optional_text_is_none_or_non_blank(cls, value: str | None, info: ValidationInfo) -> str | None:
        return _none_or_text(value, info.field_name)

    # Requires matched_doc_id to be None for NOT_IN_CATALOG and present for all other statuses.
    @model_validator(mode="after")
    def matched_doc_id_matches_status(self) -> "PartResolution":
        if self.load_status == "NOT_IN_CATALOG" and self.matched_doc_id is not None:
            raise ValueError("matched_doc_id must be None when load_status is NOT_IN_CATALOG.")
        if self.load_status != "NOT_IN_CATALOG" and self.matched_doc_id is None:
            raise ValueError(f"matched_doc_id is required when load_status is {self.load_status}.")
        return self


# Explicit audit record for any post-model reconciliation performed by system code.
# Logging overrides here ensures that issues like hallucinated document citations are
# surfaced transparently to evaluations and users rather than hidden by silent fixes.
class ValidationOverride(BaseModel):
    """A record of something the system corrected in the model output (never done silently)."""

    model_config = ConfigDict(extra="forbid")

    code: ValidationOverrideCode
    field_path: str
    message: str

    # Ensures field_path and message in a validation override are non-blank.
    @field_validator("field_path", "message")
    @classmethod
    def text_must_not_be_blank(cls, value: str, info: ValidationInfo) -> str:
        return _require_text(value, info.field_name)


# Internal base model holding shared Part B system metadata and cross-field validators
# inherited by both TriageResult and OutOfScopeResult to avoid duplicating audit logic.
class _ResultEnvelope(BaseModel):
    """Fields and invariants shared by both result types."""

    model_config = ConfigDict(extra="forbid")

    part_resolutions: list[PartResolution] = Field(default_factory=list)
    loaded_doc_ids: list[str] = Field(default_factory=list)
    validation_overrides: list[ValidationOverride] = Field(default_factory=list)

    # Strips loaded_doc_ids, rejects blank entries, and blocks duplicate document IDs.
    @field_validator("loaded_doc_ids")
    @classmethod
    def clean_loaded_doc_ids(cls, value: list[str]) -> list[str]:
        cleaned = [_require_text(item, "loaded_doc_ids entry") for item in value]
        duplicates = sorted({item for item in cleaned if cleaned.count(item) > 1})
        if duplicates:
            raise ValueError(f"loaded_doc_ids contains duplicates: {duplicates}.")
        return cleaned

    # Rejects duplicate mentioned_part entries case-insensitively across resolutions.
    @field_validator("part_resolutions")
    @classmethod
    def part_resolutions_are_unique(cls, value: list[PartResolution]) -> list[PartResolution]:
        seen: set[str] = set()
        for resolution in value:
            key = resolution.mentioned_part.casefold()
            if key in seen:
                raise ValueError(f"Duplicate part resolution for {resolution.mentioned_part!r}.")
            seen.add(key)
        return value

    # Verifies LOADED parts appear in loaded_doc_ids and unloaded/ineligible parts do not.
    @model_validator(mode="after")
    def resolutions_agree_with_loaded_doc_ids(self) -> "_ResultEnvelope":
        for resolution in self.part_resolutions:
            if resolution.load_status == "LOADED" and resolution.matched_doc_id not in self.loaded_doc_ids:
                raise ValueError(
                    f"{resolution.mentioned_part!r} is LOADED but {resolution.matched_doc_id!r} "
                    "is not in loaded_doc_ids."
                )
            if resolution.load_status in _NOT_LOADED_STATUSES and resolution.matched_doc_id in self.loaded_doc_ids:
                raise ValueError(
                    f"{resolution.mentioned_part!r} is {resolution.load_status} but "
                    f"{resolution.matched_doc_id!r} is in loaded_doc_ids."
                )
        return self


# Final system output for in-scope or mixed triage runs, pairing the model's TriagePayload
# with Part B audit metadata and enforcing that every cited source_doc_id was actually loaded.
class TriageResult(_ResultEnvelope):
    """A triage payload plus the system envelope."""

    outcome_type: Literal["TRIAGE"] = "TRIAGE"
    payload: TriagePayload

    # Rejects any cited hypothesis source_doc_id that is missing from loaded_doc_ids.
    @model_validator(mode="after")
    def citations_refer_to_loaded_docs(self) -> "TriageResult":
        # The caller must reconcile unknown citations first (drop them, downgrade the
        # hypothesis to GENERAL_ENGINEERING, add a ValidationOverride) and then build
        # the result, so a hallucinated source can never pass through unnoticed.
        loaded = set(self.loaded_doc_ids)
        problems = [
            f"hypotheses[{index}] cites {doc_id!r}"
            for index, hypothesis in enumerate(self.payload.hypotheses)
            for doc_id in hypothesis.source_doc_ids
            if doc_id not in loaded
        ]
        if problems:
            raise ValueError(
                "Cited source_doc_ids are not in loaded_doc_ids (record them as "
                "UNLOADED_SOURCE_DOC_ID overrides and remove them from the payload): "
                + "; ".join(problems)
            )
        return self


# Final system-level object for an out-of-scope refusal, pairing OutOfScopePayload with
# the same retrieval and override envelope. Keeping both outcomes symmetric allows
# safety docs loaded during an AC mains refusal to be tracked just like in-scope runs.
class OutOfScopeResult(_ResultEnvelope):
    """An out-of-scope payload plus the system envelope."""

    outcome_type: Literal["OUT_OF_SCOPE"] = "OUT_OF_SCOPE"
    payload: OutOfScopePayload


# Discriminated union of final system outcomes keyed by `outcome_type` for fast,
# unambiguous parsing across triage and out-of-scope results.
TriageOutcome = Annotated[TriageResult | OutOfScopeResult, Field(discriminator="outcome_type")]
