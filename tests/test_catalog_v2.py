#The file tests/test_catalog_v2.py is an offline test suite (no API calls and no network) that tests src/v2/catalog.py 
# from two angles: both against the project's real data/catalog.json file (sync and file integrity checks) and against 
# a small, controlled synthetic catalog (logic, priority, budgeting, and integration tests with src/v2/schemas.py).

"""Offline tests for src/v2/catalog.py (no API calls, no network)."""

import pytest
from pydantic import ValidationError

from scripts.index_docs import MAX_PDF_PAGES
from scripts.index_docs import SCHEMA_VERSION as INDEXER_SCHEMA_VERSION
from src.v2.catalog import (
    DEFAULT_CATALOG_PATH,
    PROJECT_ROOT,
    SAFETY_TRIGGER_PATTERNS,
    SCHEMA_VERSION,
    Catalog,
    CatalogEntry,
    build_retrieval_plan,
    extract_catalog_parts_from_text,
    load_catalog,
    lookup_part,
    match_safety_triggers,
    read_markdown,
    safety_docs_for_triggers,
)
from src.v2.schemas import OutOfScopeResult, TriageResult


# --- Fixtures and factories ------------------------------------------------------

# Builds a valid base CatalogEntry dict with sensible defaults and optional field overrides.
def entry(doc_id: str, doc_type: str, **overrides) -> dict:
    base = {
        "doc_id": doc_id,
        "doc_type": doc_type,
        "title": doc_id,
        "manufacturer": None,
        "relative_path": f"data/{doc_id.split(':')[1]}.md",
        "sha256": "0" * 64,
        "page_count": None,
        "eligible": True,
        "ineligible_reason": None,
        "summary": "",
        "triggers": [],
        "part_numbers": [],
        "aliases": [],
        "variants": [],
    }
    base.update(overrides)
    return base

# Validates and builds a Catalog instance from one or more entry dicts.
def make_catalog(*docs: dict) -> Catalog:
    return Catalog.model_validate({"schema_version": SCHEMA_VERSION, "documents": list(docs)})

# Builds a valid eligible DATASHEET entry dict with a default page_count of 10.
def sheet(stem: str, **overrides) -> dict:
    overrides.setdefault("page_count", 10)
    return entry(f"datasheet:{stem}", "DATASHEET", **overrides)

# Builds an ineligible DATASHEET entry dict with the given ineligibility reason.
def ineligible_sheet(stem: str, reason: str = "EXCEEDS_MAX_PAGES_35", **overrides) -> dict:
    return sheet(stem, eligible=False, ineligible_reason=reason, **overrides)

# Reusable sample catalog entry dicts covering safety SOPs, playbooks, and eligible/ineligible datasheets.
SAFETY_SMOKE = entry(
    "safety:smoke", "SAFETY_SOP", triggers=["BURNING_OR_SMOKE", "SHORT_CIRCUIT", "THERMAL_HAZARD"]
)
SAFETY_HV = entry("safety:hv", "SAFETY_SOP", triggers=["HIGH_VOLTAGE", "AC_MAINS"])
PB_A = entry("playbook:a", "PLAYBOOK")
PB_B = entry("playbook:b", "PLAYBOOK")
PB_C = entry("playbook:c", "PLAYBOOK")
PB_BAD = entry("playbook:bad", "PLAYBOOK", eligible=False, ineligible_reason="WHATEVER")

LM = sheet(
    "lm2596",
    part_numbers=["LM2596"],
    aliases=["buck module"],
    variants=["LM2596S-5.0", "LM2596S-ADJ"],
)
TPS = sheet("tps62130", part_numbers=["TPS62130"], aliases=["Tiny Buck"])
BIG = ineligible_sheet("big_soc", part_numbers=["BIGSOC"], variants=["BIGSOC-A", "BIGSOC-B"])
BROKEN = ineligible_sheet("broken", reason="PDF_READ_ERROR", part_numbers=["BRK1"])

# Provides a standard synthetic Catalog fixture containing all sample document types and states.
@pytest.fixture
def catalog() -> Catalog:
    return make_catalog(PB_A, PB_B, PB_C, PB_BAD, SAFETY_HV, SAFETY_SMOKE, LM, TPS, BIG, BROKEN)


# --- Real catalog / loading --------------------------------------------------------

# Verifies the real catalog.json loads, matches schema versions, and blocks mutation.
def test_real_catalog_loads_and_is_immutable():
    real = load_catalog()
    assert real.schema_version == INDEXER_SCHEMA_VERSION == SCHEMA_VERSION
    assert len(real.documents) >= 7
    with pytest.raises(ValidationError):
        real.documents[0].title = "changed"  # type: ignore[misc]

# Confirms load_catalog() finds catalog.json regardless of the current working directory.
def test_default_path_is_repo_relative(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert DEFAULT_CATALOG_PATH == PROJECT_ROOT / "data" / "catalog.json"
    assert load_catalog().documents

# Verifies get() and by_type() return expected entries on the real catalog.
def test_real_catalog_lookups():
    real = load_catalog()
    assert real.get("playbook:i2c_bus_hang_and_pullups").doc_type == "PLAYBOOK"
    assert real.get("nope") is None
    assert {d.doc_type for d in real.by_type("PLAYBOOK")} == {"PLAYBOOK"}
    assert len(real.by_type("SAFETY_SOP")) == 2

# Ensures by_type(..., eligible_only=True) filters out ineligible entries while preserving others.
def test_by_type_eligible_only(catalog):
    assert [d.doc_id for d in catalog.by_type("PLAYBOOK")][-1] == "playbook:bad"
    assert "playbook:bad" not in [d.doc_id for d in catalog.by_type("PLAYBOOK", eligible_only=True)]

# Verifies read_markdown() reads real playbook and safety SOP markdown files.
def test_read_real_markdown():
    real = load_catalog()
    text = read_markdown(real.get("playbook:mcu_reset_and_brownout"))
    assert text.startswith("# ")
    assert "reset" in text.lower()
    assert read_markdown(real.get("safety:smoke_short_and_thermal"))

# Rejects calling read_markdown() on a DATASHEET entry.
def test_read_markdown_rejects_datasheet():
    ds = CatalogEntry.model_validate(sheet("x"))
    with pytest.raises(ValueError, match="datasheet"):
        read_markdown(ds)

# Blocks relative_path values that traverse outside the project root.
def test_read_markdown_rejects_path_escape(tmp_path):
    bad = CatalogEntry.model_validate(entry("playbook:x", "PLAYBOOK", relative_path="../outside.md"))
    with pytest.raises(ValueError, match="escapes"):
        read_markdown(bad, tmp_path)

# Verifies read_markdown() resolves against a custom root and decodes UTF-8 characters.
def test_read_markdown_custom_root_utf8(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "x.md").write_text("# Ω title\n", encoding="utf-8")
    e = CatalogEntry.model_validate(entry("playbook:x", "PLAYBOOK"))
    assert read_markdown(e, tmp_path) == "# Ω title\n"

# Checks that every document listed in data/catalog.json points to an existing file on disk.
def test_every_real_entry_has_readable_file():
    real = load_catalog()
    for doc in real.documents:
        assert (PROJECT_ROOT / doc.relative_path).is_file()

# Ensures CatalogEntry rejects inconsistent eligibility, wrong doc_id prefixes, extra fields, and invalid doc_types.
@pytest.mark.parametrize(
    "mutation",
    [
        {"eligible": False},  # ineligible without a reason
        {"ineligible_reason": "X"},  # eligible with a reason
        {"doc_id": "playbook:wrong"},  # prefix does not match doc_type DATASHEET
        {"unexpected": 1},
        {"doc_type": "OTHER"},
    ],
)
def test_entry_validation_rejects(mutation):
    with pytest.raises(ValidationError):
        CatalogEntry.model_validate({**sheet("x"), **mutation})

# Rejects duplicate doc_ids and unsupported schema_version values in Catalog.
def test_catalog_validation_rejects_duplicates_and_bad_version():
    with pytest.raises(ValidationError, match="Duplicate"):
        make_catalog(LM, LM)
    with pytest.raises(ValidationError, match="schema_version"):
        Catalog.model_validate({"schema_version": 99, "documents": []})

# Confirms the indexer's MAX_PDF_PAGES constant aligns with a valid LoadStatus literal.
def test_indexer_reasons_map_to_load_status():
    from typing import get_args

    from src.v2.schemas import LoadStatus

    assert f"INELIGIBLE_EXCEEDS_MAX_PAGES_{MAX_PDF_PAGES}" in get_args(LoadStatus)


# --- Safety trigger contract --------------------------------------------------------

# Enforces a strict 1-to-1 match between SAFETY_TRIGGER_PATTERNS keys and catalog.json safety triggers.
def test_trigger_patterns_match_catalog_triggers_exactly():
    real = load_catalog()
    catalog_triggers = {t for d in real.by_type("SAFETY_SOP") for t in d.triggers}
    assert set(SAFETY_TRIGGER_PATTERNS) == catalog_triggers

# Verifies realistic hazard phrasings fire their expected deterministic safety triggers.
@pytest.mark.parametrize(
    "text, trigger",
    [
        ("There is smoke coming from the board", "BURNING_OR_SMOKE"),
        ("The unit is smoking", "BURNING_OR_SMOKE"),
        ("I noticed a burning smell near U3", "BURNING_OR_SMOKE"),
        ("a smell of burning plastic", "BURNING_OR_SMOKE"),
        ("it smells burnt", "BURNING_OR_SMOKE"),
        ("saw sparks when I connected the supply", "BURNING_OR_SMOKE"),
        ("scorched area around the inductor", "BURNING_OR_SMOKE"),
        ("suspected short on the 5V rail", "SHORT_CIRCUIT"),
        ("3V3 rail is shorted to GND", "SHORT_CIRCUIT"),
        ("short circuit between VIN and ground", "SHORT_CIRCUIT"),
        ("there is a dead short", "SHORT_CIRCUIT"),
        ("the regulator is overheating", "THERMAL_HAZARD"),
        ("chip is too hot to touch", "THERMAL_HAZARD"),
        ("insulation melted near the connector", "THERMAL_HAZARD"),
        ("measuring 60V+ on the input", "HIGH_VOLTAGE"),
        ("supply is 120 V", "HIGH_VOLTAGE"),
        ("1.5 kV pulse", "HIGH_VOLTAGE"),
        ("high-voltage section", "HIGH_VOLTAGE"),
        ("the board runs from AC mains", "AC_MAINS"),
        ("input is 120VAC", "AC_MAINS"),
        ("connected to 230VAC", "AC_MAINS"),
        ("plugged into the wall outlet", "AC_MAINS"),
    ],
)
def test_safety_positives(text, trigger):
    assert trigger in match_safety_triggers(text)

# Ensures common benign bench phrases do not falsely fire any safety trigger.
@pytest.mark.parametrize(
    "text",
    [
        "I need to burn firmware onto the MCU",
        "short press on the reset button",
        "it resets shortly after boot",
        "applied thermal paste to the heatsink",
        "the rail reads 3.75V",
        "ripple of 120mV on the rail",
        "VDD is 12V and 5V is fine",
        "ran a smoke test on the new build",
        "using a SparkFun breakout",
        "UART prints garbage at 115200",
        "12VAC adapter",
        "short on time",
    ],
)
def test_safety_false_positive_guards(text):
    assert match_safety_triggers(text) == ()

# Verifies fired safety triggers preserve SAFETY_TRIGGER_PATTERNS dictionary order.
def test_triggers_returned_in_stable_order():
    fired = match_safety_triggers("smoke and a shorted rail on 230VAC mains")
    assert list(fired) == [k for k in SAFETY_TRIGGER_PATTERNS if k in fired]

# Checks that safety_docs_for_triggers() maps fired triggers to matching SOP entries in catalog order.
def test_safety_docs_for_triggers_intersects(catalog):
    docs = safety_docs_for_triggers(("AC_MAINS",), catalog)
    assert [d.doc_id for d in docs] == ["safety:hv"]
    assert safety_docs_for_triggers((), catalog) == ()
    both = safety_docs_for_triggers(("AC_MAINS", "SHORT_CIRCUIT"), catalog)
    assert [d.doc_id for d in both] == ["safety:hv", "safety:smoke"]

# Ensures ineligible SAFETY_SOP entries are excluded by safety_docs_for_triggers().
def test_safety_docs_skip_ineligible():
    bad = entry("safety:old", "SAFETY_SOP", triggers=["AC_MAINS"], eligible=False, ineligible_reason="X")
    assert safety_docs_for_triggers(("AC_MAINS",), make_catalog(bad)) == ()


# --- lookup_part ---------------------------------------------------------------------

# Verifies a VARIANT match takes precedence over a PART_NUMBER match even if listed later.
def test_lookup_specificity_variant_beats_part_number():
    cat = make_catalog(
        sheet("a", part_numbers=["XYZ-1"]),
        sheet("b", variants=["XYZ-1"]),
    )
    m = lookup_part("xyz-1", cat)
    assert m.entry.doc_id == "datasheet:b" and m.matched_on == "VARIANT"
    assert m.missing_variant_details is None

# Verifies exact case-insensitive matches beat normalized matches within the same tier.
def test_lookup_exact_beats_normalized():
    cat = make_catalog(sheet("a", variants=["AB-12"]), sheet("b", variants=["AB12"]))
    assert lookup_part("ab12", cat).entry.doc_id == "datasheet:b"
    assert lookup_part("AB 12", cat).entry.doc_id == "datasheet:a"  # first normalized hit

# Confirms normalization treats case, spaces, hyphens, underscores, and surrounding whitespace equivalently.
def test_lookup_normalization_ignores_case_space_hyphen_underscore(catalog):
    for text in ("lm2596s-5.0", "LM2596S 5.0", "lm2596s_5.0", " LM2596S-5.0 "):
        m = lookup_part(text, catalog)
        assert m.entry.doc_id == "datasheet:lm2596" and m.matched_on == "VARIANT"

# Ensures exact PART_NUMBER matches take precedence over exact ALIAS matches.
def test_lookup_part_numbers_before_aliases():
    cat = make_catalog(sheet("a", aliases=["FOO"]), sheet("b", part_numbers=["FOO"]))
    m = lookup_part("foo", cat)
    assert (m.entry.doc_id, m.matched_on) == ("datasheet:b", "PART_NUMBER")

# Verifies an exact ALIAS match outranks a normalized PART_NUMBER match per _LOOKUP_ORDER.
def test_lookup_exact_alias_beats_normalized_part_number():
    cat = make_catalog(sheet("a", part_numbers=["F-OO"]), sheet("b", aliases=["F OO"]))
    m = lookup_part("F OO", cat)
    assert (m.entry.doc_id, m.matched_on) == ("datasheet:b", "ALIAS")

# Checks alias matching, normalized alias matching, and normalized part-number matching.
def test_lookup_alias_and_normalized_family(catalog):
    assert lookup_part("Buck Module", catalog).matched_on == "ALIAS"
    assert lookup_part("tiny-buck", catalog).entry.doc_id == "datasheet:tps62130"
    assert lookup_part("tps 62130", catalog).matched_on == "PART_NUMBER"

# Returns None for unknown parts, blank strings, and punctuation-only strings.
def test_lookup_misses(catalog):
    assert lookup_part("NE555", catalog) is None
    assert lookup_part("   ", catalog) is None
    assert lookup_part("---", catalog) is None

# Ensures lookup_part() searches only DATASHEET entries and ignores playbooks.
def test_lookup_ignores_non_datasheets():
    cat = make_catalog(entry("playbook:x", "PLAYBOOK", part_numbers=["ZZ1"]))
    assert lookup_part("ZZ1", cat) is None

# Verifies missing_variant_details is set only on family/alias matches for entries that list variants.
def test_missing_variant_details_family_vs_variant_vs_no_variants(catalog):
    family = lookup_part("LM2596", catalog)
    assert "not specified" in family.missing_variant_details
    assert "LM2596S-5.0" in family.missing_variant_details and "LM2596S-ADJ" in family.missing_variant_details
    assert lookup_part("buck module", catalog).missing_variant_details is not None
    assert lookup_part("LM2596S-ADJ", catalog).missing_variant_details is None
    assert lookup_part("TPS62130", catalog).missing_variant_details is None  # no variants listed

# Confirms missing_variant_details is still populated when matching an ineligible datasheet at family level.
def test_missing_variant_details_on_ineligible_entry(catalog):
    m = lookup_part("BIGSOC", catalog)
    assert not m.entry.eligible and m.missing_variant_details is not None


# --- extract_catalog_parts_from_text ---------------------------------------------------

# Ensures a longer matched variant claims its span so its shorter family prefix is not also reported.
def test_extract_variant_wins_over_family_prefix(catalog):
    assert extract_catalog_parts_from_text("Using LM2596S-5.0 on the bench", catalog) == ("LM2596S-5.0",)

# Extracts a standalone family part name when no variant suffix is present.
def test_extract_family_alone(catalog):
    assert extract_catalog_parts_from_text("the LM2596 gets hot", catalog) == ("LM2596",)

# Requires non-alphanumeric boundaries around extracted part terms.
def test_extract_alphanumeric_boundaries(catalog):
    assert extract_catalog_parts_from_text("LM2596X and XLM2596 and LM25961", catalog) == ()
    assert extract_catalog_parts_from_text("(LM2596), then TPS62130.", catalog) == ("LM2596", "TPS62130")

# Ignores common hardware designators and tokens not present in the catalog.
def test_extract_ignores_bench_tokens(catalog):
    text = "R12 and C4 are fine, GPIO14 toggles, I2C1 is stuck, 3V3 rail sags, U7 gets warm"
    assert extract_catalog_parts_from_text(text, catalog) == ()

# Preserves original text order and first-seen casing while deduplicating case-insensitively.
def test_extract_dedupes_case_insensitively_in_text_order(catalog):
    text = "tps62130 first, then LM2596, TPS62130 again, lm2596 too"
    assert extract_catalog_parts_from_text(text, catalog) == ("tps62130", "LM2596")

# Extracts both a variant and its family name when they appear separately in the text.
def test_extract_variant_and_family_both_present(catalog):
    text = "LM2596S-5.0 works but the plain LM2596 does not"
    assert extract_catalog_parts_from_text(text, catalog) == ("LM2596S-5.0", "LM2596")

# Extracts terms belonging to ineligible datasheets as well as datasheet aliases.
def test_extract_finds_ineligible_and_aliases(catalog):
    assert extract_catalog_parts_from_text("BIGSOC and the Buck Module", catalog) == ("BIGSOC", "Buck Module")

# Returns an empty tuple when the catalog has no datasheets or the report is empty.
def test_extract_with_no_datasheets_or_empty_text():
    assert extract_catalog_parts_from_text("LM2596", make_catalog(PB_A)) == ()
    assert extract_catalog_parts_from_text("", make_catalog(LM)) == ()


# --- build_retrieval_plan: safety ---------------------------------------------------------

# Loads deterministic safety SOPs even when the Router returns no doc_ids.
def test_safety_sop_survives_when_router_returns_nothing(catalog):
    plan = build_retrieval_plan("There is smoke from the board", catalog)
    assert [d.doc_id for d in plan.safety_docs] == ["safety:smoke"]
    assert plan.triggered_safety_rules == ("BURNING_OR_SMOKE",)
    assert plan.loaded_doc_ids == ("safety:smoke",)

# Deduplicates safety SOPs picked by both deterministic triggers and the Router.
def test_safety_not_duplicated_when_router_and_regex_agree(catalog):
    plan = build_retrieval_plan("smoke!", catalog, router_doc_ids=["safety:smoke"])
    assert plan.loaded_doc_ids == ("safety:smoke",)
    assert len(plan.safety_docs) == 1

# Loads Router-selected safety SOPs even when no deterministic regex fires.
def test_router_safety_pick_without_regex_hit_is_loaded(catalog):
    plan = build_retrieval_plan("board is quiet", catalog, router_doc_ids=["safety:hv"])
    assert plan.loaded_doc_ids == ("safety:hv",)
    assert plan.triggered_safety_rules == ()

# Ensures safety SOP loading is never limited by playbook or datasheet budgets.
def test_safety_is_uncapped_by_budgets(catalog):
    plan = build_retrieval_plan(
        "smoke on 230VAC mains", catalog, max_playbooks=0, max_datasheets=0
    )
    assert {d.doc_id for d in plan.safety_docs} == {"safety:smoke", "safety:hv"}


# --- build_retrieval_plan: playbooks and ignored ids ----------------------------------------------

# Caps playbooks to the default budget of 2 while preserving Router order and removing duplicates.
def test_playbooks_capped_in_router_order_and_deduped(catalog):
    plan = build_retrieval_plan(
        "x", catalog, router_doc_ids=["playbook:c", "playbook:a", "playbook:c", "playbook:b"]
    )
    assert [d.doc_id for d in plan.playbook_docs] == ["playbook:c", "playbook:a"]
    assert plan.ignored_router_doc_ids == ()

# Verifies custom max_playbooks values including 3 and 0.
def test_playbook_budget_configurable(catalog):
    ids = ["playbook:a", "playbook:b", "playbook:c"]
    assert len(build_retrieval_plan("x", catalog, router_doc_ids=ids, max_playbooks=3).playbook_docs) == 3
    assert build_retrieval_plan("x", catalog, router_doc_ids=ids, max_playbooks=0).playbook_docs == ()

# Records unknown doc_ids and ineligible non-datasheet docs in ignored_router_doc_ids without duplicates.
def test_unknown_and_ineligible_ids_ignored_cleanly():
    cat = make_catalog(
        PB_A, PB_BAD, SAFETY_HV, entry("safety:old", "SAFETY_SOP", eligible=False, ineligible_reason="X")
    )
    plan = build_retrieval_plan(
        "x",
        cat,
        router_doc_ids=["nope", "playbook:bad", "playbook:a", "nope", "safety:old", "playbook:bad"],
    )
    assert plan.ignored_router_doc_ids == ("nope", "playbook:bad", "safety:old")
    assert plan.loaded_doc_ids == ("playbook:a",)

# Raises ValueError when max_playbooks or max_datasheets is negative.
def test_negative_budget_raises(catalog):
    with pytest.raises(ValueError):
        build_retrieval_plan("x", catalog, max_playbooks=-1)
    with pytest.raises(ValueError):
        build_retrieval_plan("x", catalog, max_datasheets=-1)

# Verifies loaded_doc_ids are ordered as safety SOPs, then playbooks, then datasheets.
def test_loaded_doc_ids_order_safety_playbook_datasheet(catalog):
    plan = build_retrieval_plan(
        "smoke from LM2596S-5.0 and TPS62130", catalog, router_doc_ids=["playbook:a", "datasheet:tps62130"]
    )
    assert plan.loaded_doc_ids == ("safety:smoke", "playbook:a", "datasheet:tps62130")  # Router datasheet wins the slot

# Returns empty loaded_doc_ids and part_resolutions for an empty report with no Router picks.
def test_empty_report_gives_empty_plan(catalog):
    plan = build_retrieval_plan("", catalog)
    assert plan.loaded_doc_ids == () and plan.part_resolutions == ()


# --- build_retrieval_plan: datasheets ---------------------------------------------------------------

# Helper mapping each PartResolution by its mentioned_part string for concise assertions.
def resolution_map(plan):
    return {r.mentioned_part: r for r in plan.part_resolutions}

# Loads the first eligible datasheet under the default budget of 1 and marks the second DROPPED_BY_BUDGET.
def test_datasheet_budget_one_second_eligible_dropped(catalog):
    plan = build_retrieval_plan("x", catalog, router_mentioned_parts=["TPS62130", "LM2596S-5.0"])
    res = resolution_map(plan)
    assert res["TPS62130"].load_status == "LOADED"
    assert res["LM2596S-5.0"].load_status == "DROPPED_BY_BUDGET"
    assert res["LM2596S-5.0"].matched_doc_id == "datasheet:lm2596"
    assert plan.loaded_doc_ids == ("datasheet:tps62130",)

# Gives Router-mentioned parts priority over parts extracted from the raw user report.
def test_router_part_priority_over_text_match(catalog):
    plan = build_retrieval_plan("the TPS62130 is hot", catalog, router_mentioned_parts=["LM2596S-5.0"])
    assert [r.mentioned_part for r in plan.part_resolutions] == ["LM2596S-5.0", "TPS62130"]
    assert plan.loaded_doc_ids == ("datasheet:lm2596",)

# Ensures NOT_IN_CATALOG and INELIGIBLE_* parts do not consume the datasheet budget slot.
def test_ineligible_and_not_in_catalog_do_not_burn_budget(catalog):
    plan = build_retrieval_plan(
        "x", catalog, router_mentioned_parts=["NE555", "BIGSOC-A", "BRK1", "TPS62130"]
    )
    res = resolution_map(plan)
    assert res["NE555"].load_status == "NOT_IN_CATALOG" and res["NE555"].matched_doc_id is None
    assert res["BIGSOC-A"].load_status == "INELIGIBLE_EXCEEDS_MAX_PAGES_35"
    assert res["BRK1"].load_status == "INELIGIBLE_PDF_READ_ERROR"
    assert res["TPS62130"].load_status == "LOADED"
    assert plan.loaded_doc_ids == ("datasheet:tps62130",)

# Allows two variants resolving to the same datasheet to both be LOADED using one budget slot.
def test_same_document_variants_share_one_slot(catalog):
    plan = build_retrieval_plan("x", catalog, router_mentioned_parts=["LM2596S-5.0", "LM2596S-ADJ"])
    assert [r.load_status for r in plan.part_resolutions] == ["LOADED", "LOADED"]
    assert plan.loaded_doc_ids == ("datasheet:lm2596",)
    assert len(plan.datasheet_docs) == 1

# Marks multiple variants of an already-dropped datasheet as DROPPED_BY_BUDGET.
def test_same_document_dropped_stays_dropped(catalog):
    plan = build_retrieval_plan(
        "x", catalog, router_mentioned_parts=["TPS62130", "LM2596S-5.0", "LM2596S-ADJ"]
    )
    assert [r.load_status for r in plan.part_resolutions] == ["LOADED", "DROPPED_BY_BUDGET", "DROPPED_BY_BUDGET"]

# Strips blanks and deduplicates mentioned parts case-insensitively across Router and text inputs.
def test_mentioned_parts_deduped_case_insensitively(catalog):
    plan = build_retrieval_plan(
        "TPS62130 again", catalog, router_mentioned_parts=["tps62130", "  TPS62130 ", ""]
    )
    assert [r.mentioned_part for r in plan.part_resolutions] == ["tps62130"]

# Confirms missing_variant_details is reported independently of LOADED, DROPPED_BY_BUDGET, or INELIGIBLE status.
def test_missing_variant_details_orthogonal_to_status(catalog):
    plan = build_retrieval_plan("x", catalog, router_mentioned_parts=["TPS62130", "LM2596", "BIGSOC", "LM2596S-ADJ"])
    res = resolution_map(plan)
    assert res["LM2596"].load_status == "DROPPED_BY_BUDGET" and res["LM2596"].missing_variant_details
    assert res["BIGSOC"].load_status.startswith("INELIGIBLE_") and res["BIGSOC"].missing_variant_details
    assert res["LM2596S-ADJ"].missing_variant_details is None
    assert res["TPS62130"].missing_variant_details is None

    loaded_family = build_retrieval_plan("x", catalog, router_mentioned_parts=["LM2596"])
    only = loaded_family.part_resolutions[0]
    assert only.load_status == "LOADED" and only.missing_variant_details

    missing = build_retrieval_plan("x", catalog, router_mentioned_parts=["NE555"])
    assert missing.part_resolutions[0].missing_variant_details is None

# A Router datasheet no candidate part verified via lookup_part is ignored, never loaded or synthesized.
def test_router_datasheet_without_lookup_match_is_ignored_eligible(catalog):
    plan = build_retrieval_plan("x", catalog, router_doc_ids=["datasheet:tps62130"])
    assert plan.part_resolutions == ()
    assert plan.datasheet_docs == () and plan.loaded_doc_ids == ()
    assert plan.ignored_router_doc_ids == ("datasheet:tps62130",)

# An unverified ineligible Router datasheet is ignored too: no synthesized INELIGIBLE_* resolution.
def test_router_datasheet_without_lookup_match_is_ignored_ineligible(catalog):
    plan = build_retrieval_plan("x", catalog, router_doc_ids=["datasheet:big_soc", "datasheet:big_soc"])
    assert plan.part_resolutions == () and plan.loaded_doc_ids == ()
    assert plan.ignored_router_doc_ids == ("datasheet:big_soc",)

# A look-alike part (MAX485E vs MAX485) must not smuggle in the other part's datasheet.
def test_lookalike_part_does_not_load_router_datasheet():
    catalog = make_catalog(sheet("max485", part_numbers=["MAX485"], aliases=["MAX485ESA"]))
    plan = build_retrieval_plan(
        "MAX485E transceiver stuck",
        catalog,
        router_doc_ids=["datasheet:max485"],
        router_mentioned_parts=["MAX485E"],
    )
    assert "datasheet:max485" not in plan.loaded_doc_ids and plan.datasheet_docs == ()
    assert plan.ignored_router_doc_ids == ("datasheet:max485",)
    assert [(r.mentioned_part, r.load_status, r.matched_doc_id) for r in plan.part_resolutions] == [
        ("MAX485E", "NOT_IN_CATALOG", None)
    ]

# Does not synthesize a duplicate PartResolution when a mentioned part already maps to the Router datasheet.
def test_router_datasheet_id_not_duplicated_when_already_covered(catalog):
    plan = build_retrieval_plan(
        "x", catalog, router_doc_ids=["datasheet:tps62130"], router_mentioned_parts=["TPS62130"]
    )
    assert len(plan.part_resolutions) == 1

# Avoids synthesizing duplicate resolutions for Router datasheets already covered as ineligible or dropped.
def test_router_datasheet_id_covered_even_when_ineligible_or_dropped(catalog):
    plan = build_retrieval_plan(
        "x",
        catalog,
        router_doc_ids=["datasheet:big_soc", "datasheet:lm2596"],
        router_mentioned_parts=["TPS62130", "BIGSOC", "LM2596"],
    )
    assert len(plan.part_resolutions) == 3

# Applies max_datasheets budget to synthesized resolutions from Router datasheet picks.
def test_verified_router_datasheets_respect_budget(catalog):
    plan = build_retrieval_plan(
        "x",
        catalog,
        router_doc_ids=["datasheet:tps62130", "datasheet:lm2596"],
        router_mentioned_parts=["LM2596", "TPS62130"],
    )
    assert plan.loaded_doc_ids == ("datasheet:tps62130",)
    assert {r.mentioned_part: r.load_status for r in plan.part_resolutions} == {
        "LM2596": "DROPPED_BY_BUDGET",
        "TPS62130": "LOADED",
    }
    assert plan.ignored_router_doc_ids == ()

# Verifies max_datasheets works when increased to 2 or reduced to 0.
def test_larger_datasheet_budget(catalog):
    plan = build_retrieval_plan("x", catalog, router_mentioned_parts=["TPS62130", "LM2596"], max_datasheets=2)
    assert plan.loaded_doc_ids == ("datasheet:tps62130", "datasheet:lm2596")
    zero = build_retrieval_plan("x", catalog, router_mentioned_parts=["TPS62130"], max_datasheets=0)
    assert zero.part_resolutions[0].load_status == "DROPPED_BY_BUDGET"

# Ensures RetrievalPlan is frozen and exposes loaded_doc_ids as a tuple.
def test_plan_is_immutable(catalog):
    plan = build_retrieval_plan("smoke", catalog)
    with pytest.raises(AttributeError):
        plan.loaded_doc_ids = ()  # type: ignore[misc]
    assert isinstance(plan.loaded_doc_ids, tuple)

# Verifies identical inputs always produce equal RetrievalPlan outputs.
def test_plan_is_deterministic(catalog):
    args = dict(
        user_report="smoke near LM2596 and TPS62130",
        catalog=catalog,
        router_doc_ids=["playbook:b", "datasheet:big_soc"],
        router_mentioned_parts=["BIGSOC"],
    )
    assert build_retrieval_plan(**args) == build_retrieval_plan(**args)


# --- Integration with v2 schemas --------------------------------------------------------------------

# Builds a minimal valid TriagePayload dict, switching grounding based on whether source_ids is non-empty.
def _payload(source_ids: list[str]) -> dict:
    grounded = bool(source_ids)
    return {
        "outcome_type": "TRIAGE",
        "scope_status": "IN_SCOPE",
        "scope_note": None,
        "category": "POWER",
        "secondary_categories": [],
        "severity": "HIGH",
        "confidence": "MEDIUM",
        "safety_warning": None,
        "hypotheses": [
            {
                "statement": "Output capacitor degraded",
                "grounding": "DOCUMENT_GROUNDED" if grounded else "GENERAL_ENGINEERING",
                "source_doc_ids": source_ids,
            }
        ],
        "diagnostic_steps": [{"kind": "SAFETY", "requires_power_off": True, "instruction": "Power off."}],
        "missing_info": [],
    }

# Confirms RetrievalPlan outputs plug directly into TriageResult and pass all envelope validators.
def test_plan_output_validates_in_triage_result(catalog):
    plan = build_retrieval_plan(
        "smoke from LM2596 and BIGSOC, also NE555, TPS62130",
        catalog,
        router_doc_ids=["playbook:a", "datasheet:lm2596"],
        router_mentioned_parts=["NE555", "LM2596"],
    )
    statuses = {r.load_status for r in plan.part_resolutions}
    assert {"LOADED", "NOT_IN_CATALOG", "DROPPED_BY_BUDGET"} & statuses
    result = TriageResult(
        payload=_payload(["datasheet:lm2596", "safety:smoke"]),
        part_resolutions=list(plan.part_resolutions),
        loaded_doc_ids=list(plan.loaded_doc_ids),
    )
    assert result.loaded_doc_ids == list(plan.loaded_doc_ids)

# Confirms RetrievalPlan outputs validate cleanly inside OutOfScopeResult.
def test_plan_output_validates_in_out_of_scope_result(catalog):
    plan = build_retrieval_plan("120VAC mains board, BIGSOC", catalog, router_mentioned_parts=["BIGSOC"])
    result = OutOfScopeResult(
        payload={
            "outcome_type": "OUT_OF_SCOPE",
            "out_of_scope_domain": "AC_MAINS",
            "reason": "Mains work.",
            "suggested_redirect": "Qualified electrician.",
            "safety_warning": "De-energize.",
        },
        part_resolutions=list(plan.part_resolutions),
        loaded_doc_ids=list(plan.loaded_doc_ids),
    )
    assert "safety:hv" in result.loaded_doc_ids

# Ensures TriageResult rejects a citation to a datasheet that build_retrieval_plan dropped by budget.
def test_unloaded_citation_still_rejected_with_plan_ids(catalog):
    plan = build_retrieval_plan("x", catalog, router_mentioned_parts=["TPS62130", "LM2596"])
    with pytest.raises(ValidationError, match="not in loaded_doc_ids"):
        TriageResult(
            payload=_payload(["datasheet:lm2596"]),  # dropped by budget
            part_resolutions=list(plan.part_resolutions),
            loaded_doc_ids=list(plan.loaded_doc_ids),
        )


# --- Router datasheet priority ------------------------------------------------------------------------

# Gives an eligible Router-picked datasheet priority over an earlier part extracted from user text.
def test_router_datasheet_wins_budget_over_earlier_text_part(catalog):
    plan = build_retrieval_plan(
        "LM2596 first, then TPS62130 on the bench",
        catalog,
        router_doc_ids=["datasheet:tps62130"],
    )
    res = resolution_map(plan)
    assert res["TPS62130"].load_status == "LOADED"
    assert res["LM2596"].load_status == "DROPPED_BY_BUDGET"
    assert plan.loaded_doc_ids == ("datasheet:tps62130",)
    assert len(plan.part_resolutions) == 2  # no synthesized duplicate

# Preserves the user's real mentioned_part text and missing_variant_details when a Router datasheet wins.
def test_router_datasheet_keeps_real_mentioned_part_and_variant_details(catalog):
    plan = build_retrieval_plan(
        "TPS62130 first, then LM2596 on the bench",
        catalog,
        router_doc_ids=["datasheet:lm2596"],
    )
    res = resolution_map(plan)
    assert res["LM2596"].load_status == "LOADED"
    assert res["LM2596"].missing_variant_details and "LM2596S-5.0" in res["LM2596"].missing_variant_details
    assert res["TPS62130"].load_status == "DROPPED_BY_BUDGET"
    assert "datasheet:lm2596" not in res

# Confirms an eligible Router doc_id datasheet wins the budget over an unrelated router_mentioned_part.
def test_router_datasheet_beats_router_mentioned_parts_too(catalog):
    plan = build_retrieval_plan(
        "x", catalog, router_doc_ids=["datasheet:lm2596"], router_mentioned_parts=["TPS62130", "LM2596"]
    )
    assert [(r.mentioned_part, r.load_status) for r in plan.part_resolutions] == [
        ("TPS62130", "DROPPED_BY_BUDGET"),
        ("LM2596", "LOADED"),
    ]

# Ensures an ineligible Router datasheet does not consume a budget slot needed by an eligible part.
def test_ineligible_router_datasheet_does_not_reserve_budget(catalog):
    plan = build_retrieval_plan(
        "x", catalog, router_doc_ids=["datasheet:big_soc"], router_mentioned_parts=["TPS62130"]
    )
    assert plan.loaded_doc_ids == ("datasheet:tps62130",)

# Verifies multiple Router-picked datasheets compete for the budget in Router order ahead of text parts.
def test_router_datasheet_priority_with_bigger_budget(catalog):
    plan = build_retrieval_plan(
        "LM2596 and TPS62130",
        catalog,
        router_doc_ids=["datasheet:tps62130", "datasheet:lm2596"],
        max_datasheets=1,
    )
    res = resolution_map(plan)
    assert res["TPS62130"].load_status == "LOADED" and res["LM2596"].load_status == "DROPPED_BY_BUDGET"
