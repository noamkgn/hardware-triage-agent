"""Offline tests for src/v2/schemas.py. No API calls: the SDK is used only as a schema generator."""

import copy
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from scripts.index_docs import build_catalog
from src.schemas import Category as V1Category
from src.schemas import TriageResult as V1TriageResult
from src.v2.schemas import (
    Category,
    Confidence,
    DiagnosticStep,
    Hypothesis,
    LoadStatus,
    ModelTriageOutput,
    OutOfScopePayload,
    OutOfScopeResult,
    PartResolution,
    Severity,
    TriageOutcome,
    TriagePayload,
    TriageResult,
    ValidationOverride,
)


# --- factories (fresh dicts so each test can mutate its own copy) --------------

# Builds a valid DiagnosticStep dictionary with optional field overrides for tests.
def step_data(**overrides: Any) -> dict:
    return {
        "kind": "SAFETY",
        "requires_power_off": True,
        "instruction": "Power off the board and disconnect the supply.",
        **overrides,
    }

# Builds a valid Hypothesis dictionary with optional field overrides for tests.
def hypothesis_data(**overrides: Any) -> dict:
    return {
        "statement": "Decoupling capacitor shorted on the 3V3 rail.",
        "grounding": "DOCUMENT_GROUNDED",
        "source_doc_ids": ["playbook:power_rail_bringup_and_shorts"],
        **overrides,
    }

# Builds a complete valid TriagePayload dictionary with two hypotheses and two steps.
def triage_payload_data(**overrides: Any) -> dict:
    return {
        "outcome_type": "TRIAGE",
        "scope_status": "IN_SCOPE",
        "scope_note": None,
        "category": "POWER",
        "secondary_categories": ["THERMAL"],
        "severity": "HIGH",
        "confidence": "MEDIUM",
        "safety_warning": None,
        "hypotheses": [
            hypothesis_data(),
            hypothesis_data(
                statement="Regulator is overloaded by a downstream fault.",
                grounding="GENERAL_ENGINEERING",
                source_doc_ids=[],
            ),
        ],
        "diagnostic_steps": [
            step_data(),
            step_data(kind="MEASUREMENT", requires_power_off=True, instruction="Measure 3V3 to ground."),
        ],
        "missing_info": ["Scope capture of the 3V3 rail"],
        **overrides,
    }


# Builds a fresh valid OutOfScopePayload dictionary with optional field overrides.
def out_of_scope_data(**overrides: Any) -> dict:
    return {
        "outcome_type": "OUT_OF_SCOPE",
        "out_of_scope_domain": "BOM_SOURCING",
        "reason": "The question is about choosing a supplier, not about a fault.",
        "suggested_redirect": "Ask the purchasing team.",
        "safety_warning": None,
        **overrides,
    }

# Builds a fresh valid PartResolution dictionary for a LOADED part with optional overrides.
def part_data(**overrides: Any) -> dict:
    return {
        "mentioned_part": "LM2596",
        "load_status": "LOADED",
        "matched_doc_id": "datasheet:LM2596",
        **overrides,
    }

# Builds a valid TriageResult envelope dictionary whose loaded_doc_ids match the default payload.
def triage_result_data(**overrides: Any) -> dict:
    return {
        "payload": triage_payload_data(),
        "loaded_doc_ids": ["playbook:power_rail_bringup_and_shorts"],
        **overrides,
    }

# Builds a valid OutOfScopeResult envelope dictionary wrapping out_of_scope_data.
def out_of_scope_result_data(**overrides: Any) -> dict:
    return {"payload": out_of_scope_data(), **overrides}


# --- vocabularies stay in sync with v1 and with the indexer --------------------

# Ensures v2 Category, Severity, and Confidence Literals stay identical to the v1 schema.
def test_category_severity_confidence_match_v1():
    v1_fields = V1TriageResult.model_fields
    assert get_args(Category) == get_args(V1Category)
    assert get_args(Severity) == get_args(v1_fields["severity"].annotation)
    assert get_args(Confidence) == get_args(v1_fields["confidence"].annotation)

# Builds a temp catalog with oversized and corrupt PDFs and checks every ineligible_reason exists in LoadStatus.
def test_ineligible_load_statuses_match_indexer_reasons(tmp_path: Path, capsys):
    """Build a real catalog with an oversized and a corrupt PDF and compare reason strings."""
    from pypdf import PdfWriter

    data = tmp_path / "data"
    (data / "datasheets").mkdir(parents=True)
    writer = PdfWriter()
    for _ in range(36):
        writer.add_blank_page(width=72, height=72)
    with open(data / "datasheets" / "BIG.pdf", "wb") as f:
        writer.write(f)
    (data / "datasheets" / "BROKEN.pdf").write_bytes(b"not a pdf")

    catalog = build_catalog(data, data / "catalog.json", tmp_path)
    capsys.readouterr()  # the indexer prints warnings; they are expected here

    reasons = {doc["ineligible_reason"] for doc in catalog["documents"]}
    assert reasons == {"EXCEEDS_MAX_PAGES_35", "PDF_READ_ERROR"}
    statuses = set(get_args(LoadStatus))
    ineligible_statuses = {
        s.removeprefix("INELIGIBLE_") for s in statuses if s.startswith("INELIGIBLE_")
    }
    assert ineligible_statuses == reasons


# --- DiagnosticStep -------------------------------------------------------------

# Verifies a valid DiagnosticStep parses cleanly and strips surrounding whitespace from instruction.
def test_diagnostic_step_valid_and_instruction_stripped():
    step = DiagnosticStep(**step_data(instruction="  Inspect L3 visually.  "))
    assert step.instruction == "Inspect L3 visually."
    assert step.kind == "SAFETY"

# Rejects empty or whitespace-only instructions in DiagnosticStep.
@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_diagnostic_step_rejects_blank_instruction(blank):
    with pytest.raises(ValidationError):
        DiagnosticStep(**step_data(instruction=blank))

# Confirms a SAFETY step can validly set requires_power_off to False.
def test_safety_step_does_not_force_power_off():
    step = DiagnosticStep(**step_data(kind="SAFETY", requires_power_off=False))
    assert step.requires_power_off is False

# Verifies DiagnosticStep accepts all three allowed StepKind values.
@pytest.mark.parametrize("kind", ["SAFETY", "ISOLATION", "MEASUREMENT"])
def test_diagnostic_step_accepts_every_kind(kind):
    assert DiagnosticStep(**step_data(kind=kind)).kind == kind

# Rejects invalid step kinds, missing required fields, and unexpected extra fields.
def test_diagnostic_step_rejects_unknown_kind_missing_field_and_extra():
    with pytest.raises(ValidationError):
        DiagnosticStep(**step_data(kind="REPAIR"))
    for field in ("kind", "requires_power_off", "instruction"):
        data = step_data()
        del data[field]
        with pytest.raises(ValidationError):
            DiagnosticStep(**data)
    with pytest.raises(ValidationError):
        DiagnosticStep(**step_data(note="extra"))


# --- Hypothesis -----------------------------------------------------------------

# Verifies both DOCUMENT_GROUNDED and GENERAL_ENGINEERING hypotheses parse validly.
def test_hypothesis_valid_grounded_and_general():
    grounded = Hypothesis(**hypothesis_data())
    assert grounded.source_doc_ids == ["playbook:power_rail_bringup_and_shorts"]
    general = Hypothesis(**hypothesis_data(grounding="GENERAL_ENGINEERING", source_doc_ids=[]))
    assert general.source_doc_ids == []

# Trims whitespace from hypothesis statement and rejects whitespace-only statements.
def test_hypothesis_statement_stripped_and_blank_rejected():
    assert Hypothesis(**hypothesis_data(statement="  Cold joint on U5.  ")).statement == "Cold joint on U5."
    with pytest.raises(ValidationError):
        Hypothesis(**hypothesis_data(statement="   "))

# Strips whitespace and removes duplicate source_doc_ids while preserving first-seen order.
def test_hypothesis_source_ids_are_stripped_and_deduplicated_in_order():
    hypothesis = Hypothesis(**hypothesis_data(source_doc_ids=[" b:two ", "a:one", "b:two", "a:one "]))
    assert hypothesis.source_doc_ids == ["b:two", "a:one"]

# Rejects any empty or whitespace-only string inside source_doc_ids.
@pytest.mark.parametrize("bad_entry", ["", "   "])
def test_hypothesis_rejects_blank_source_id_entry(bad_entry):
    with pytest.raises(ValidationError):
        Hypothesis(**hypothesis_data(source_doc_ids=["a:one", bad_entry]))

# Requires at least one source_doc_id when grounding is DOCUMENT_GROUNDED.
def test_document_grounded_requires_sources():
    with pytest.raises(ValidationError, match="DOCUMENT_GROUNDED"):
        Hypothesis(**hypothesis_data(grounding="DOCUMENT_GROUNDED", source_doc_ids=[]))

# Forbids citing any source_doc_ids when grounding is GENERAL_ENGINEERING.
def test_general_engineering_must_not_cite_sources():
    with pytest.raises(ValidationError, match="GENERAL_ENGINEERING"):
        Hypothesis(**hypothesis_data(grounding="GENERAL_ENGINEERING", source_doc_ids=["a:one"]))

# Allows arbitrary doc_id strings on Hypothesis so unknown IDs reach system reconciliation.
def test_hypothesis_does_not_restrict_doc_id_format():
    # v3 user uploads use other ids, and hallucinated ids must surface later as overrides.
    ids = ["upload:board_notes", "totally made up", "datasheet:ZZZ"]
    assert Hypothesis(**hypothesis_data(source_doc_ids=ids)).source_doc_ids == ids

# Rejects invalid grounding literals and unexpected extra fields on Hypothesis.
def test_hypothesis_rejects_unknown_grounding_and_extra():
    with pytest.raises(ValidationError):
        Hypothesis(**hypothesis_data(grounding="GUESS"))
    with pytest.raises(ValidationError):
        Hypothesis(**hypothesis_data(confidence="HIGH"))


# --- TriagePayload --------------------------------------------------------------

# Verifies a complete valid TriagePayload parses with all expected values and list lengths.
def test_triage_payload_valid():
    payload = TriagePayload(**triage_payload_data())
    assert payload.outcome_type == "TRIAGE"
    assert payload.scope_status == "IN_SCOPE"
    assert payload.secondary_categories == ["THERMAL"]
    assert len(payload.hypotheses) == 2
    assert len(payload.diagnostic_steps) == 2

# Ensures TriagePayload has no summary field and rejects summary if provided.
def test_triage_payload_has_no_summary_field():
    assert "summary" not in TriagePayload.model_fields
    with pytest.raises(ValidationError):
        TriagePayload(**triage_payload_data(summary="A free-text summary."))

# Normalizes None, empty, and whitespace-only scope_note values to None for IN_SCOPE.
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_in_scope_blank_scope_note_is_none(blank):
    assert TriagePayload(**triage_payload_data(scope_note=blank)).scope_note is None

# Rejects a non-empty scope_note when scope_status is IN_SCOPE.
def test_in_scope_rejects_scope_note():
    with pytest.raises(ValidationError, match="IN_SCOPE"):
        TriagePayload(**triage_payload_data(scope_note="Some note"))

# Accepts MIXED_HARDWARE_ONLY with a non-empty scope_note and strips whitespace.
def test_mixed_requires_scope_note_and_strips_it():
    payload = TriagePayload(
        **triage_payload_data(scope_status="MIXED_HARDWARE_ONLY", scope_note="  Firmware bug set aside.  ")
    )
    assert payload.scope_note == "Firmware bug set aside."

# Rejects None or blank scope_note when scope_status is MIXED_HARDWARE_ONLY.
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_mixed_rejects_missing_or_blank_scope_note(blank):
    with pytest.raises(ValidationError, match="MIXED_HARDWARE_ONLY"):
        TriagePayload(**triage_payload_data(scope_status="MIXED_HARDWARE_ONLY", scope_note=blank))

# Converts empty or whitespace-only safety_warning strings to None.
@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_triage_safety_warning_blank_becomes_none(blank):
    assert TriagePayload(**triage_payload_data(safety_warning=blank)).safety_warning is None

# Strips leading and trailing whitespace from a real safety_warning.
def test_triage_safety_warning_text_is_stripped():
    payload = TriagePayload(**triage_payload_data(safety_warning="  Power off first.  "))
    assert payload.safety_warning == "Power off first."

# Deduplicates secondary_categories and removes the primary category if repeated there.
def test_secondary_categories_dedupe_and_drop_primary_like_v1():
    payload = TriagePayload(
        **triage_payload_data(category="POWER", secondary_categories=["POWER", "THERMAL", "THERMAL", "MEMORY"])
    )
    assert payload.secondary_categories == ["THERMAL", "MEMORY"]

# Raises a ValidationError when more than two unique secondary categories are given instead of truncating.
def test_secondary_categories_more_than_two_unique_raises_not_truncates():
    with pytest.raises(ValidationError, match="at most 2"):
        TriagePayload(**triage_payload_data(secondary_categories=["THERMAL", "MEMORY", "FIRMWARE"]))

# Checks the max-2 secondary categories limit only after dropping duplicates and the primary category.
def test_secondary_categories_limit_counts_after_cleanup():
    payload = TriagePayload(
        **triage_payload_data(category="POWER", secondary_categories=["POWER", "THERMAL", "THERMAL", "MEMORY", "POWER"])
    )
    assert payload.secondary_categories == ["THERMAL", "MEMORY"]

# Allows an empty list for secondary_categories.
def test_secondary_categories_empty_is_allowed():
    assert TriagePayload(**triage_payload_data(secondary_categories=[])).secondary_categories == []

# Rejects TriagePayload when given 0 or 4 hypotheses.
@pytest.mark.parametrize("count", [0, 4])
def test_hypotheses_count_must_be_between_1_and_3(count):
    hypotheses = [
        hypothesis_data(statement=f"Hypothesis number {i}", grounding="GENERAL_ENGINEERING", source_doc_ids=[])
        for i in range(count)
    ]
    with pytest.raises(ValidationError, match="1 to 3"):
        TriagePayload(**triage_payload_data(hypotheses=hypotheses))

# Accepts TriagePayload with 1, 2, or 3 distinct hypotheses.
@pytest.mark.parametrize("count", [1, 2, 3])
def test_hypotheses_count_boundaries_are_accepted(count):
    hypotheses = [
        hypothesis_data(statement=f"Hypothesis number {i}", grounding="GENERAL_ENGINEERING", source_doc_ids=[])
        for i in range(count)
    ]
    assert len(TriagePayload(**triage_payload_data(hypotheses=hypotheses)).hypotheses) == count

# Rejects duplicate hypothesis statements ignoring letter case and surrounding whitespace.
def test_duplicate_hypothesis_statements_are_rejected_case_insensitively():
    general = {"grounding": "GENERAL_ENGINEERING", "source_doc_ids": []}
    hypotheses = [
        hypothesis_data(statement="Cold solder joint on U5.", **general),
        hypothesis_data(statement="  COLD SOLDER JOINT ON U5.  ", **general),
    ]
    with pytest.raises(ValidationError, match="Duplicate"):
        TriagePayload(**triage_payload_data(hypotheses=hypotheses))

# Rejects TriagePayload when diagnostic_steps is an empty list.
def test_diagnostic_steps_must_not_be_empty():
    with pytest.raises(ValidationError, match="at least one"):
        TriagePayload(**triage_payload_data(diagnostic_steps=[]))

# Strips whitespace from missing_info entries, drops blank items, and allows an empty list.
def test_missing_info_is_stripped_and_blanks_dropped():
    payload = TriagePayload(**triage_payload_data(missing_info=["  Scope capture ", "", "   ", "Log"]))
    assert payload.missing_info == ["Scope capture", "Log"]
    assert TriagePayload(**triage_payload_data(missing_info=[])).missing_info == []

# Ensures omitting any field from TriagePayload raises a ValidationError.
@pytest.mark.parametrize(
    "field", list(TriagePayload.model_fields)
)
def test_triage_payload_requires_every_field(field):
    data = triage_payload_data()
    del data[field]
    with pytest.raises(ValidationError):
        TriagePayload(**data)

# Rejects invalid values for every Literal-typed field in TriagePayload.
@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("outcome_type", "OUT_OF_SCOPE"),
        ("scope_status", "OUT_OF_SCOPE"),
        ("category", "ELECTRICAL"),
        ("secondary_categories", ["NOT_A_CATEGORY"]),
        ("severity", "SEVERE"),
        ("confidence", "VERY_HIGH"),
    ],
)
def test_triage_payload_rejects_invalid_literals(field, bad_value):
    with pytest.raises(ValidationError):
        TriagePayload(**triage_payload_data(**{field: bad_value}))

# Rejects any unexpected extra field on TriagePayload.
def test_triage_payload_forbids_extra_fields():
    with pytest.raises(ValidationError):
        TriagePayload(**triage_payload_data(extra_field=1))


# --- OutOfScopePayload ----------------------------------------------------------

# Verifies a standard valid OutOfScopePayload parses cleanly.
def test_out_of_scope_payload_valid():
    payload = OutOfScopePayload(**out_of_scope_data())
    assert payload.out_of_scope_domain == "BOM_SOURCING"
    assert payload.safety_warning is None

# Confirms OutOfScopePayload accepts all seven defined OutOfScopeDomain values.
@pytest.mark.parametrize(
    "domain",
    [
        "CIRCUIT_DESIGN",
        "BOM_SOURCING",
        "RF_EMI_LAYOUT",
        "PURE_SOFTWARE",
        "AC_MAINS",
        "COMPLIANCE_OR_SIGNOFF",
        "OTHER",
    ],
)
def test_out_of_scope_accepts_every_domain(domain):
    assert OutOfScopePayload(**out_of_scope_data(out_of_scope_domain=domain)).out_of_scope_domain == domain

# Rejects an out_of_scope_domain value not in OutOfScopeDomain.
def test_out_of_scope_rejects_unknown_domain():
    with pytest.raises(ValidationError):
        OutOfScopePayload(**out_of_scope_data(out_of_scope_domain="FIRMWARE"))

# Strips whitespace and rejects blank strings for reason and suggested_redirect.
@pytest.mark.parametrize("field", ["reason", "suggested_redirect"])
def test_out_of_scope_text_is_stripped_and_blank_rejected(field):
    assert getattr(OutOfScopePayload(**out_of_scope_data(**{field: "  text  "})), field) == "text"
    for blank in ("", "   "):
        with pytest.raises(ValidationError):
            OutOfScopePayload(**out_of_scope_data(**{field: blank}))

# Normalizes empty or whitespace-only safety_warning values to None in OutOfScopePayload.
@pytest.mark.parametrize("blank", ["", "   "])
def test_out_of_scope_blank_safety_warning_becomes_none(blank):
    assert OutOfScopePayload(**out_of_scope_data(safety_warning=blank)).safety_warning is None

# Preserves and strips a real safety_warning for hazardous out-of-scope domains like AC_MAINS.
def test_out_of_scope_keeps_real_safety_warning():
    payload = OutOfScopePayload(
        **out_of_scope_data(
            out_of_scope_domain="AC_MAINS",
            safety_warning="  Stop. Unplug the device and do not touch it.  ",
        )
    )
    assert payload.safety_warning == "Stop. Unplug the device and do not touch it."

# Ensures omitting any field from OutOfScopePayload raises a ValidationError.
@pytest.mark.parametrize("field", list(OutOfScopePayload.model_fields))
def test_out_of_scope_requires_every_field(field):
    data = out_of_scope_data()
    del data[field]
    with pytest.raises(ValidationError):
        OutOfScopePayload(**data)

# Rejects mismatched outcome_type or unexpected extra fields on OutOfScopePayload.
def test_out_of_scope_rejects_wrong_outcome_type_and_extra():
    with pytest.raises(ValidationError):
        OutOfScopePayload(**out_of_scope_data(outcome_type="TRIAGE"))
    with pytest.raises(ValidationError):
        OutOfScopePayload(**out_of_scope_data(steps=["do something"]))


# --- ModelTriageOutput ----------------------------------------------------------

# Verifies ModelTriageOutput parses a TRIAGE payload dict into a TriagePayload instance.
def test_model_output_parses_triage_payload():
    output = ModelTriageOutput.model_validate({"result": triage_payload_data()})
    assert isinstance(output.result, TriagePayload)

# Verifies ModelTriageOutput parses an OUT_OF_SCOPE payload dict into an OutOfScopePayload instance.
def test_model_output_parses_out_of_scope_payload():
    output = ModelTriageOutput.model_validate({"result": out_of_scope_data()})
    assert isinstance(output.result, OutOfScopePayload)

# Rejects unknown outcome_type values or mismatched outcome_type and payload fields.
def test_model_output_rejects_mismatched_or_unknown_outcome():
    with pytest.raises(ValidationError):
        ModelTriageOutput.model_validate({"result": {**triage_payload_data(), "outcome_type": "MAYBE"}})
    # A TRIAGE-tagged object carrying out-of-scope fields matches neither payload.
    with pytest.raises(ValidationError):
        ModelTriageOutput.model_validate({"result": {**out_of_scope_data(), "outcome_type": "TRIAGE"}})

# Rejects extra top-level keys and missing result key on ModelTriageOutput.
def test_model_output_forbids_extra_root_fields_and_requires_result():
    with pytest.raises(ValidationError):
        ModelTriageOutput.model_validate({"result": triage_payload_data(), "extra": 1})
    with pytest.raises(ValidationError):
        ModelTriageOutput.model_validate({})

# Verifies serializing ModelTriageOutput to JSON and parsing it back preserves equality.
@pytest.mark.parametrize("make_payload", [triage_payload_data, out_of_scope_data])
def test_model_output_json_round_trip(make_payload):
    original = ModelTriageOutput.model_validate({"result": make_payload()})
    restored = ModelTriageOutput.model_validate_json(original.model_dump_json())
    assert type(restored.result) is type(original.result)
    assert restored == original


# --- PartResolution -------------------------------------------------------------

# Verifies a valid LOADED PartResolution parses cleanly with missing_variant_details defaulting to None.
def test_part_resolution_valid_loaded():
    part = PartResolution(**part_data())
    assert part.matched_doc_id == "datasheet:LM2596"
    assert part.missing_variant_details is None

# Strips leading and trailing whitespace from all text fields in PartResolution.
def test_part_resolution_strips_text():
    part = PartResolution(
        mentioned_part="  LM2596  ",
        load_status="LOADED",
        matched_doc_id=" datasheet:LM2596 ",
        missing_variant_details="  which package?  ",
    )
    assert part.mentioned_part == "LM2596"
    assert part.matched_doc_id == "datasheet:LM2596"
    assert part.missing_variant_details == "which package?"

# Allows NOT_IN_CATALOG PartResolution with matched_doc_id omitted (None).
def test_part_resolution_not_in_catalog_needs_no_doc_id():
    part = PartResolution(mentioned_part="XYZ123", load_status="NOT_IN_CATALOG")
    assert part.matched_doc_id is None

# Rejects NOT_IN_CATALOG when a matched_doc_id is present.
def test_part_resolution_not_in_catalog_rejects_doc_id():
    with pytest.raises(ValidationError, match="NOT_IN_CATALOG"):
        PartResolution(**part_data(load_status="NOT_IN_CATALOG"))

# Requires matched_doc_id for every LoadStatus other than NOT_IN_CATALOG.
@pytest.mark.parametrize(
    "status",
    ["LOADED", "INELIGIBLE_EXCEEDS_MAX_PAGES_35", "INELIGIBLE_PDF_READ_ERROR", "DROPPED_BY_BUDGET"],
)
def test_part_resolution_other_statuses_require_doc_id(status):
    assert PartResolution(**part_data(load_status=status)).load_status == status
    with pytest.raises(ValidationError, match="required"):
        PartResolution(**part_data(load_status=status, matched_doc_id=None))

# Rejects blank strings in optional system text fields instead of silently converting them to None.
@pytest.mark.parametrize("blank", ["", "   "])
def test_part_resolution_blank_optional_text_is_rejected_not_converted(blank):
    with pytest.raises(ValidationError, match="blank"):
        PartResolution(**part_data(matched_doc_id=blank))
    with pytest.raises(ValidationError, match="blank"):
        PartResolution(**part_data(missing_variant_details=blank))
    with pytest.raises(ValidationError, match="blank"):
        PartResolution(mentioned_part="XYZ", load_status="NOT_IN_CATALOG", matched_doc_id=blank)

# Rejects blank mentioned_part, unknown load_status values, and unexpected extra fields.
def test_part_resolution_rejects_blank_part_unknown_status_and_extra():
    with pytest.raises(ValidationError):
        PartResolution(**part_data(mentioned_part="  "))
    with pytest.raises(ValidationError):
        PartResolution(**part_data(load_status="UPLOADED"))
    with pytest.raises(ValidationError):
        PartResolution(**part_data(file_id="file-123"))


# --- ValidationOverride ---------------------------------------------------------

# Builds a fresh valid ValidationOverride dictionary with optional field overrides.
def override_data(**overrides: Any) -> dict:
    return {
        "code": "UNLOADED_SOURCE_DOC_ID",
        "field_path": "hypotheses[0].source_doc_ids",
        "message": "Removed 'datasheet:FAKE': it was not loaded.",
        **overrides,
    }

# Verifies ValidationOverride parses validly and strips whitespace from field_path and message.
def test_validation_override_valid_and_stripped():
    override = ValidationOverride(**override_data(field_path="  a.b  ", message="  msg  "))
    assert override.field_path == "a.b"
    assert override.message == "msg"

# Rejects whitespace-only values for field_path and message in ValidationOverride.
@pytest.mark.parametrize("field", ["field_path", "message"])
def test_validation_override_rejects_blank_text(field):
    with pytest.raises(ValidationError):
        ValidationOverride(**override_data(**{field: "   "}))

# Rejects unknown override codes and extra fields on ValidationOverride.
def test_validation_override_rejects_unknown_code_and_extra():
    with pytest.raises(ValidationError):
        ValidationOverride(**override_data(code="SOMETHING_ELSE"))
    with pytest.raises(ValidationError):
        ValidationOverride(**override_data(severity="HIGH"))


# --- TriageResult / OutOfScopeResult envelope ----------------------------------------

# Verifies default outcome_type and empty metadata lists when constructing TriageResult.
def test_triage_result_defaults():
    result = TriageResult(payload=triage_payload_data(hypotheses=[
        hypothesis_data(grounding="GENERAL_ENGINEERING", source_doc_ids=[])
    ]))
    assert result.outcome_type == "TRIAGE"
    assert result.part_resolutions == []
    assert result.loaded_doc_ids == []
    assert result.validation_overrides == []

# Verifies default outcome_type and empty metadata lists when constructing OutOfScopeResult.
def test_out_of_scope_result_defaults():
    result = OutOfScopeResult(payload=out_of_scope_data())
    assert result.outcome_type == "OUT_OF_SCOPE"
    assert result.part_resolutions == []
    assert result.loaded_doc_ids == []
    assert result.validation_overrides == []

# Ensures default metadata lists are created fresh per instance and never shared.
def test_default_lists_are_not_shared_between_instances():
    first = OutOfScopeResult(payload=out_of_scope_data())
    first.loaded_doc_ids.append("a:one")
    assert OutOfScopeResult(payload=out_of_scope_data()).loaded_doc_ids == []

# Strips surrounding whitespace from loaded_doc_ids on both TriageResult and OutOfScopeResult.
@pytest.mark.parametrize("make", [triage_result_data, out_of_scope_result_data])
def test_loaded_doc_ids_are_stripped(make):
    model = TriageResult if make is triage_result_data else OutOfScopeResult
    assert model(**make(loaded_doc_ids=["  playbook:power_rail_bringup_and_shorts  "])).loaded_doc_ids == [
        "playbook:power_rail_bringup_and_shorts"
    ]

# Rejects blank entries and duplicate IDs in loaded_doc_ids on both result envelopes.
@pytest.mark.parametrize("make", [triage_result_data, out_of_scope_result_data])
def test_loaded_doc_ids_reject_blank_and_duplicates(make):
    model = TriageResult if make is triage_result_data else OutOfScopeResult
    with pytest.raises(ValidationError, match="blank"):
        model(**make(loaded_doc_ids=["a:one", "  "]))
    with pytest.raises(ValidationError, match="duplicates"):
        model(**make(loaded_doc_ids=["a:one", " a:one"]))

# Rejects duplicate mentioned_part entries case-insensitively in part_resolutions.
@pytest.mark.parametrize("model", [TriageResult, OutOfScopeResult])
def test_part_resolutions_reject_case_insensitive_duplicates(model):
    base = triage_result_data() if model is TriageResult else out_of_scope_result_data()
    parts = [
        part_data(mentioned_part="LM2596", load_status="NOT_IN_CATALOG", matched_doc_id=None),
        part_data(mentioned_part="  lm2596 ", load_status="NOT_IN_CATALOG", matched_doc_id=None),
    ]
    with pytest.raises(ValidationError, match="Duplicate"):
        model(**{**base, "part_resolutions": parts})

# Requires a LOADED part's matched_doc_id to appear in loaded_doc_ids.
def test_loaded_part_must_be_in_loaded_doc_ids():
    data = triage_result_data(
        loaded_doc_ids=["playbook:power_rail_bringup_and_shorts"],
        part_resolutions=[part_data()],  # datasheet:LM2596 is not loaded
    )
    with pytest.raises(ValidationError, match="LOADED"):
        TriageResult(**data)

    data["loaded_doc_ids"].append("datasheet:LM2596")
    assert TriageResult(**data).part_resolutions[0].load_status == "LOADED"

# Forbids ineligible or budget-dropped part doc_ids from appearing in loaded_doc_ids.
@pytest.mark.parametrize(
    "status",
    ["INELIGIBLE_EXCEEDS_MAX_PAGES_35", "INELIGIBLE_PDF_READ_ERROR", "DROPPED_BY_BUDGET"],
)
def test_not_loaded_statuses_must_not_appear_in_loaded_doc_ids(status):
    part = part_data(load_status=status)
    ok = out_of_scope_result_data(part_resolutions=[part], loaded_doc_ids=[])
    assert OutOfScopeResult(**ok).part_resolutions[0].load_status == status

    bad = out_of_scope_result_data(part_resolutions=[part], loaded_doc_ids=["datasheet:LM2596"])
    with pytest.raises(ValidationError, match=status):
        OutOfScopeResult(**bad)

# Confirms NOT_IN_CATALOG parts pass envelope validation without any loaded_doc_ids requirement.
def test_not_in_catalog_part_has_no_loaded_constraint():
    part = part_data(mentioned_part="XYZ", load_status="NOT_IN_CATALOG", matched_doc_id=None)
    result = TriageResult(**triage_result_data(part_resolutions=[part]))
    assert result.part_resolutions[0].matched_doc_id is None

# Rejects TriageResult when a hypothesis cites a doc_id absent from loaded_doc_ids.
def test_cited_source_doc_must_be_loaded():
    data = triage_result_data(loaded_doc_ids=[])  # hypothesis 0 cites a playbook
    with pytest.raises(ValidationError, match="playbook:power_rail_bringup_and_shorts"):
        TriageResult(**data)

# Ensures citation checking scans all hypotheses and pinpoints the exact offending index and doc_id.
def test_every_cited_source_is_checked_across_hypotheses():
    hypotheses = [
        hypothesis_data(source_doc_ids=["a:one"], statement="First cause."),
        hypothesis_data(source_doc_ids=["a:one", "b:two"], statement="Second cause."),
        hypothesis_data(source_doc_ids=["c:three"], statement="Third cause."),
    ]
    data = triage_result_data(
        payload=triage_payload_data(hypotheses=hypotheses), loaded_doc_ids=["a:one"]
    )
    with pytest.raises(ValidationError) as exc_info:
        TriageResult(**data)
    message = str(exc_info.value)
    assert "hypotheses[0]" not in message
    assert "hypotheses[1] cites 'b:two'" in message
    assert "hypotheses[2] cites 'c:three'" in message

# Verifies TriageResult succeeds after a hallucinated citation is removed, downgraded, and logged as an override.
def test_reconciled_hallucinated_citation_builds_with_an_override():
    """The caller drops the unknown citation, downgrades the hypothesis, and records an override."""
    reconciled = triage_payload_data(
        hypotheses=[
            hypothesis_data(
                grounding="GENERAL_ENGINEERING", source_doc_ids=[], statement="Shorted capacitor."
            )
        ]
    )
    override = override_data(message="Removed 'datasheet:FAKE': it was not loaded.")
    result = TriageResult(payload=reconciled, validation_overrides=[override])
    assert result.validation_overrides[0].code == "UNLOADED_SOURCE_DOC_ID"

# Confirms OutOfScopeResult accepts loaded_doc_ids without requiring hypotheses to cite them.
def test_out_of_scope_result_has_no_grounding_check():
    result = OutOfScopeResult(
        **out_of_scope_result_data(loaded_doc_ids=["safety:high_voltage_and_ac_mains"])
    )
    assert result.loaded_doc_ids == ["safety:high_voltage_and_ac_mains"]

# Rejects mismatched payload types, wrong outcome_type, and extra fields on both result envelopes.
def test_results_reject_wrong_payload_type_outcome_type_and_extra():
    with pytest.raises(ValidationError):
        TriageResult(payload=out_of_scope_data())
    with pytest.raises(ValidationError):
        OutOfScopeResult(payload=triage_payload_data(hypotheses=[
            hypothesis_data(grounding="GENERAL_ENGINEERING", source_doc_ids=[])
        ]))
    with pytest.raises(ValidationError):
        TriageResult(**triage_result_data(outcome_type="OUT_OF_SCOPE"))
    with pytest.raises(ValidationError):
        OutOfScopeResult(**out_of_scope_result_data(outcome_type="TRIAGE"))
    with pytest.raises(ValidationError):
        TriageResult(**triage_result_data(file_id="file-123"))
    with pytest.raises(ValidationError):
        OutOfScopeResult(**out_of_scope_result_data(file_id="file-123"))

# Ensures constructing TriageResult or OutOfScopeResult without a payload raises ValidationError.
def test_results_require_a_payload():
    with pytest.raises(ValidationError):
        TriageResult()
    with pytest.raises(ValidationError):
        OutOfScopeResult()

# Allows distinct mentioned_part entries to map to the same loaded matched_doc_id.
def test_distinct_parts_can_share_a_matched_doc_id():
    parts = [
        part_data(mentioned_part="LM2596", matched_doc_id="datasheet:LM2596"),
        part_data(mentioned_part="LM2596S-5.0", matched_doc_id="datasheet:LM2596"),
    ]
    result = TriageResult(
        **triage_result_data(
            loaded_doc_ids=["playbook:power_rail_bringup_and_shorts", "datasheet:LM2596"],
            part_resolutions=parts,
        )
    )
    assert [p.mentioned_part for p in result.part_resolutions] == ["LM2596", "LM2596S-5.0"]
    assert [p.matched_doc_id for p in result.part_resolutions] == [
        "datasheet:LM2596",
        "datasheet:LM2596",
    ]

# --- TriageOutcome (discriminated union) ------------------------------------------
outcome_adapter = TypeAdapter(TriageOutcome)

# Builds a fully populated TriageResult with docs, part resolutions, and overrides for tests.
def full_triage_result() -> TriageResult:
    return TriageResult(
        **triage_result_data(
            loaded_doc_ids=["playbook:power_rail_bringup_and_shorts", "datasheet:LM2596"],
            part_resolutions=[
                part_data(missing_variant_details="Package suffix not given."),
                part_data(mentioned_part="XYZ123", load_status="NOT_IN_CATALOG", matched_doc_id=None),
            ],
            validation_overrides=[override_data()],
        )
    )

# Verifies TriageOutcome dispatches raw dicts to TriageResult or OutOfScopeResult using outcome_type.
def test_outcome_dispatches_on_outcome_type():
    assert isinstance(
        outcome_adapter.validate_python({**triage_result_data(), "outcome_type": "TRIAGE"}),
        TriageResult,
    )
    assert isinstance(
        outcome_adapter.validate_python({**out_of_scope_result_data(), "outcome_type": "OUT_OF_SCOPE"}),
        OutOfScopeResult,
    )

# Verifies JSON serialization and deserialization preserve type and equality for both TriageOutcome variants.
def test_outcome_json_round_trip_for_both_types():
    for original in (full_triage_result(), OutOfScopeResult(**out_of_scope_result_data())):
        restored = outcome_adapter.validate_json(outcome_adapter.dump_json(original))
        assert type(restored) is type(original)
        assert restored == original

# Confirms TriageOutcome accepts an already-built TriageResult instance and returns it as-is.
def test_outcome_accepts_existing_instances():
    result = full_triage_result()
    assert outcome_adapter.validate_python(result) is result

# Rejects raw dicts with an unknown or missing outcome_type when validating TriageOutcome.
def test_outcome_rejects_unknown_or_missing_outcome_type():
    with pytest.raises(ValidationError):
        outcome_adapter.validate_python({**triage_result_data(), "outcome_type": "MAYBE"})
    # The wrapper defaults outcome_type on construction, but a raw dict must carry it
    # for the discriminated union to pick a type.
    with pytest.raises(ValidationError):
        outcome_adapter.validate_python(triage_result_data())

# Ensures validating through TriageOutcome still runs inner envelope validators like citation checks.
def test_outcome_still_enforces_envelope_invariants():
    with pytest.raises(ValidationError):
        outcome_adapter.validate_python({**triage_result_data(), "outcome_type": "TRIAGE", "loaded_doc_ids": []})


# --- OpenAI Strict JSON Schema compatibility (offline: the SDK only builds the schema) ----
FORBIDDEN_KEYWORDS = {
    "minLength", "maxLength", "minItems", "maxItems", "pattern", "discriminator", "oneOf", "uniqueItems"
}

# Recursively yields every JSON Schema dict node while skipping property and definition key names.
def walk_schema_nodes(node: Any):
    """Yield every schema node, treating `properties` keys as names rather than keywords."""
    if isinstance(node, list):
        for item in node:
            yield from walk_schema_nodes(item)
        return
    if not isinstance(node, dict):
        return
    yield node
    for key, value in node.items():
        if key == "properties" and isinstance(value, dict):
            for property_schema in value.values():
                yield from walk_schema_nodes(property_schema)
        elif key in ("$defs", "definitions") and isinstance(value, dict):
            for definition in value.values():
                yield from walk_schema_nodes(definition)
        elif isinstance(value, (dict, list)):
            yield from walk_schema_nodes(value)

# Builds the OpenAI strict JSON Schema format dict for ModelTriageOutput once per test module.
@pytest.fixture(scope="module")
def strict_text_format() -> dict:
    # The exact helper that client.responses.parse(text_format=...) uses to build the request.
    from openai.lib._parsing._responses import type_to_text_format_param

    return type_to_text_format_param(ModelTriageOutput)

# Verifies the OpenAI text_format wrapper sets type=json_schema, strict=True, and name=ModelTriageOutput.
def test_strict_text_format_envelope(strict_text_format):
    assert strict_text_format["type"] == "json_schema"
    assert strict_text_format["strict"] is True
    assert strict_text_format["name"] == "ModelTriageOutput"

# Confirms the root node of the generated strict schema has type "object".
def test_strict_schema_root_is_an_object(strict_text_format):
    assert strict_text_format["schema"]["type"] == "object"

# Ensures every schema object sets additionalProperties=False, lists all properties as required, and defines all Part A models.
def test_strict_schema_objects_are_closed_and_fully_required(strict_text_format):
    schema = strict_text_format["schema"]
    object_nodes = [
        node for node in walk_schema_nodes(schema) if node.get("type") == "object" or "properties" in node
    ]
    assert len(object_nodes) >= 5  # root + DiagnosticStep, Hypothesis, TriagePayload, OutOfScopePayload

    for node in object_nodes:
        assert node.get("additionalProperties") is False, node.get("title")
        required = node.get("required")
        assert isinstance(required, list), node.get("title")
        assert sorted(required) == sorted(node["properties"]), node.get("title")

    defined = set(schema["$defs"])
    assert {"DiagnosticStep", "Hypothesis", "TriagePayload", "OutOfScopePayload"} <= defined

# Verifies the generated strict schema contains none of OpenAI's unsupported JSON Schema keywords.
def test_strict_schema_has_no_forbidden_keywords(strict_text_format):
    found = {key for node in walk_schema_nodes(strict_text_format["schema"]) for key in node} & FORBIDDEN_KEYWORDS
    assert found == set()

# Sanity-checks walk_schema_nodes by verifying it detects the discriminator keyword in TriageOutcome.
def test_keyword_walker_detects_a_discriminated_union():
    """Sanity check on the walker: the discriminated TriageOutcome must be flagged."""
    schema = TypeAdapter(TriageOutcome).json_schema()
    found = {key for node in walk_schema_nodes(schema) for key in node} & FORBIDDEN_KEYWORDS
    assert "discriminator" in found

# Confirms repeated schema generation produces identical output without mutating prior results.
def test_strict_schema_is_not_mutated_between_calls(strict_text_format):
    from openai.lib._parsing._responses import type_to_text_format_param

    assert type_to_text_format_param(ModelTriageOutput) == copy.deepcopy(strict_text_format)

# Ensures no Part B system envelope classes leak into the OpenAI strict schema definitions.
def test_strict_schema_is_independent_of_the_system_envelope(strict_text_format):
    defined = set(strict_text_format["schema"]["$defs"])
    assert not {"TriageResult", "OutOfScopeResult", "PartResolution", "ValidationOverride"} & defined

# Verifies every Part A schema class inherits from BaseModel and sets extra="forbid".
def test_all_model_emitted_classes_are_pydantic_models():
    for cls in (DiagnosticStep, Hypothesis, TriagePayload, OutOfScopePayload, ModelTriageOutput):
        assert issubclass(cls, BaseModel)
        assert cls.model_config["extra"] == "forbid"
