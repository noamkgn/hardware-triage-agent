# Catalog.py is the deterministic engine (without an LLM) that decides which documents to load for a single run. It loads the document
# index, identifies part names and safety warning keywords in the user's text, combines them with the Router's picks under budget 
# constraints, and returns a final loading plan (RetrievalPlan).

"""Deterministic catalog, part lookup and retrieval budgeting for v2.

Implements the non-LLM half of docs/DESIGN_CANVAS.md Step 3: loading
`data/catalog.json`, resolving part numbers, matching safety triggers with regexes,
and unioning that with the Intake Router's picks under the per-run budget.

Everything here is offline and deterministic. The only imports are the standard
library, pydantic and `src.v2.schemas` (for `PartResolution` and `LoadStatus`).
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, model_validator

from src.v2.schemas import LoadStatus, PartResolution

# Repo-root convention is the same as scripts/index_docs.py: derived from this file,
# never from the current working directory. This file is <root>/src/v2/catalog.py.
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CATALOG_PATH = PROJECT_ROOT / "data" / "catalog.json"

SCHEMA_VERSION = 1  # must match scripts/index_docs.py (a test checks this)
DEFAULT_MAX_PLAYBOOKS = 2
DEFAULT_MAX_DATASHEETS = 1

DocType = Literal["SAFETY_SOP", "PLAYBOOK", "DATASHEET"]
MatchedOn = Literal["VARIANT", "PART_NUMBER", "ALIAS"]

_DOC_ID_PREFIX: dict[str, str] = {
    "SAFETY_SOP": "safety:",
    "PLAYBOOK": "playbook:",
    "DATASHEET": "datasheet:",
}


# ==============================================================================
# Catalog models (exact shape written by scripts/index_docs.py)
# ==============================================================================

# Immutable Pydantic model for a single document entry in data/catalog.json.
class CatalogEntry(BaseModel):
    """One document in data/catalog.json. Immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str
    doc_type: DocType
    title: str
    manufacturer: str | None
    relative_path: str
    sha256: str
    page_count: int | None
    eligible: bool
    ineligible_reason: str | None
    summary: str
    triggers: tuple[str, ...]
    part_numbers: tuple[str, ...]
    aliases: tuple[str, ...]
    variants: tuple[str, ...]

    # Validates that doc_id prefix matches doc_type and that eligible agrees with ineligible_reason.
    @model_validator(mode="after")
    def entry_is_consistent(self) -> "CatalogEntry":
        if not self.doc_id.startswith(_DOC_ID_PREFIX[self.doc_type]):
            raise ValueError(f"doc_id {self.doc_id!r} does not match doc_type {self.doc_type}.")
        if self.eligible and self.ineligible_reason is not None:
            raise ValueError(f"{self.doc_id}: eligible entries cannot have an ineligible_reason.")
        if not self.eligible and self.ineligible_reason is None:
            raise ValueError(f"{self.doc_id}: ineligible entries need an ineligible_reason.")
        return self

# Immutable model of the full catalog, preserving on-disk document order.
class Catalog(BaseModel):
    """The whole catalog. Immutable; documents keep their on-disk (sorted) order."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int
    documents: tuple[CatalogEntry, ...]

    # Checks that schema_version is supported and all catalog doc_ids are unique.
    @model_validator(mode="after")
    def catalog_is_consistent(self) -> "Catalog":
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"schema_version {self.schema_version} is not supported (expected {SCHEMA_VERSION}).")
        ids = [doc.doc_id for doc in self.documents]
        duplicates = sorted({doc_id for doc_id in ids if ids.count(doc_id) > 1})
        if duplicates:
            raise ValueError(f"Duplicate doc_id in catalog: {duplicates}.")
        return self

    # Returns the CatalogEntry matching doc_id, or None if absent.
    def get(self, doc_id: str) -> CatalogEntry | None:
        """The entry with this doc_id, or None."""
        for doc in self.documents:
            if doc.doc_id == doc_id:
                return doc
        return None

    # Returns entries of a given DocType in catalog order, optionally filtered to eligible ones.
    def by_type(self, doc_type: DocType, eligible_only: bool = False) -> tuple[CatalogEntry, ...]:
        """Entries of one type, in catalog order, optionally only the eligible ones."""
        return tuple(
            doc for doc in self.documents if doc.doc_type == doc_type and (doc.eligible or not eligible_only)
        )

# Loads and validates catalog.json from disk, failing loudly if malformed.
def load_catalog(path: Path = DEFAULT_CATALOG_PATH) -> Catalog:
    """Read and validate a catalog file. A broken file is an error, never an empty catalog."""
    with open(path, encoding="utf-8") as f:
        return Catalog.model_validate(json.load(f))

# Reads UTF-8 text of a safety SOP or playbook while blocking datasheets and path traversal.
def read_markdown(entry: CatalogEntry, project_root: Path = PROJECT_ROOT) -> str:
    """UTF-8 text of a safety SOP or playbook. Datasheets are PDFs and are not readable here."""
    if entry.doc_type == "DATASHEET":
        raise ValueError(f"{entry.doc_id} is a datasheet PDF; read_markdown only reads Markdown documents.")
    root = Path(project_root).resolve()
    path = (root / entry.relative_path).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"{entry.doc_id}: relative_path {entry.relative_path!r} escapes the project root.")
    return path.read_text(encoding="utf-8")


# ==============================================================================
# Part lookup
# ==============================================================================

# Immutable result holding a matched datasheet entry, match level, and optional variant warning.
@dataclass(frozen=True)
class PartMatch:
    """A catalog datasheet matched by a mentioned part, plus the variant caveat (if any)."""

    entry: CatalogEntry
    matched_on: MatchedOn
    missing_variant_details: str | None

# Strips spaces, hyphens, and underscores and lowercases text for fuzzy part comparison.
def _normalize(text: str) -> str:
    """Ignore case, spaces, hyphens and underscores."""
    return re.sub(r"[\s_-]+", "", text).casefold()

# Returns the tuple of candidate strings on a CatalogEntry for the given MatchedOn tier.
def _fields(entry: CatalogEntry, matched_on: MatchedOn) -> tuple[str, ...]:
    if matched_on == "VARIANT":
        return entry.variants
    if matched_on == "PART_NUMBER":
        return entry.part_numbers
    return entry.aliases


# Strict specificity order: all exact matches before any normalized match, and
# variants before part numbers before aliases. Ties go to the first datasheet in catalog order.
_LOOKUP_ORDER: tuple[tuple[MatchedOn, bool], ...] = (
    ("VARIANT", False),
    ("VARIANT", True),
    ("PART_NUMBER", False),
    ("ALIAS", False),
    ("PART_NUMBER", True),
    ("ALIAS", True),
)

# Formats the caveat message when a part matches at family level but known variants exist.
def _missing_variant_details(mentioned: str, entry: CatalogEntry) -> str:
    return (
        f"The exact variant of {mentioned!r} was not specified; "
        f"known variants for {entry.doc_id}: {', '.join(entry.variants)}."
    )

# Resolves a mentioned part string to the highest-priority matching datasheet entry or None.
def lookup_part(mentioned_part: str, catalog: Catalog) -> PartMatch | None:
    """Resolve a part string to a catalog datasheet (eligible or not), or None.

    `missing_variant_details` is set whenever the match was at family level
    (part number or alias) and the entry lists variants, regardless of eligibility.
    """
    mentioned = mentioned_part.strip()
    if not _normalize(mentioned):
        return None
    datasheets = catalog.by_type("DATASHEET")
    for matched_on, normalized in _LOOKUP_ORDER:
        for entry in datasheets:
            for candidate in _fields(entry, matched_on):
                if normalized:
                    hit = _normalize(candidate) == _normalize(mentioned)
                else:
                    hit = candidate.casefold() == mentioned.casefold()
                if hit:
                    details = None
                    if matched_on != "VARIANT" and entry.variants:
                        details = _missing_variant_details(mentioned, entry)
                    return PartMatch(entry, matched_on, details)
    return None

# Scans raw user text for known catalog datasheet terms, preferring longer matches and preserving text order.
def extract_catalog_parts_from_text(user_report: str, catalog: Catalog) -> tuple[str, ...]:
    """Catalog terms found in raw text, in text order, as written by the user.

    Only terms that exist in a datasheet's variants, part_numbers or aliases are
    found: there is deliberately no generic part-number regex, which would flag
    bench tokens such as R12, C4, GPIO14 or 3V3. A match must not touch letters or
    digits on either side, and longer terms claim their characters first so
    "LM2596S-5.0" does not also report "LM2596".
    """
    terms = {
        term.strip()
        for entry in catalog.by_type("DATASHEET")
        for term in (*entry.variants, *entry.part_numbers, *entry.aliases)
        if term.strip()
    }
    claimed: list[tuple[int, int]] = []
    found: list[tuple[int, str]] = []
    for term in sorted(terms, key=lambda t: (-len(t), t.casefold())):
        pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)
        for match in pattern.finditer(user_report):
            start, end = match.span()
            if any(start < c_end and c_start < end for c_start, c_end in claimed):
                continue
            claimed.append((start, end))
            found.append((start, match.group(0)))

    result: list[str] = []
    seen: set[str] = set()
    for _, text in sorted(found):
        key = text.casefold()
        if key not in seen:
            seen.add(key)
            result.append(text)
    return tuple(result)


# ==============================================================================
# Deterministic safety triggers
# ==============================================================================

_NUM_NOT_PART_OF_LARGER = r"(?<![\d.])"
_MAINS_VOLTS = r"(?:1\d{2}|2\d{2}|[3-5]\d{2}|600)"
_HV_VOLTS = r"(?:[6-9]\d|[1-9]\d{2,})(?:\.\d+)?"

# Combines multiple regex fragments with OR into one case-insensitive compiled pattern.
def _compile(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


# Keys must equal the union of `triggers` over SAFETY_SOP entries in data/catalog.json
# (a test checks both directions). The patterns lean towards firing on real hazard
# wording and staying silent on common bench phrases such as "burn firmware",
# "short press", "shortly", "thermal paste", "3.75V" or "120mV".

# Purpose: A dictionary mapping each trigger name (5 categories: HIGH_VOLTAGE, AC_MAINS, BURNING_OR_SMOKE, SHORT_CIRCUIT,
#  THERMAL_HAZARD) to a compiled regex pattern. The keys here must exactly match the triggers in catalog.json.
SAFETY_TRIGGER_PATTERNS: dict[str, re.Pattern[str]] = {
    "HIGH_VOLTAGE": _compile(
        r"\bhigh[\s-]?voltage\b",
        _NUM_NOT_PART_OF_LARGER + _HV_VOLTS + r"\s*(?:V|volts?)\b",
        _NUM_NOT_PART_OF_LARGER + r"\d+(?:\.\d+)?\s*kV\b",
    ),
    "AC_MAINS": _compile(
        r"\bmains\b",
        r"\bwall\s+(?:outlet|socket|power)\b",
        r"\bline\s+voltage\b",
        _NUM_NOT_PART_OF_LARGER + _MAINS_VOLTS + r"\s*V\s?AC\b",
    ),
    "BURNING_OR_SMOKE": _compile(
        r"\bsmok(?:e|ing|ed|y)\b(?!\s+test)",
        r"\bburn(?:ing|t|ed)\s+(?:smell|odou?r|plastic|components?|resistors?|chips?|ics?|pcb|board)\b",
        r"\bburnt\b",
        r"\bsmell(?:s|ed|ing)?\b[^.\n]{0,20}\b(?:burn\w*|smoke)\b",
        r"\bspark(?:s|ed|ing)?\b",
        r"\bscorch(?:ed|ing|marks?)?\b",
    ),
    "SHORT_CIRCUIT": _compile(
        r"\bshort[\s-]?circuit(?:s|ed)?\b",
        r"\bshorted\b",
        r"\bshorts?\s+(?:to|between|across)\b",
        r"\bsuspect(?:ed)?\s+(?:a\s+)?short\b",
        r"\b(?:dead|hard|direct)\s+short\b",
    ),
    "THERMAL_HAZARD": _compile(
        r"\boverheat(?:s|ed|ing)?\b",
        r"\btoo\s+hot\s+to\s+(?:touch|hold)\b",
        r"\bhot\s+to\s+(?:the\s+)?touch\b",
        r"\b(?:extremely|very|dangerously)\s+hot\b",
        r"\bthermal\s+runaway\b",
        r"\bburning\s+hot\b",
        r"\bmelt(?:s|ed|ing)\b",
        r"\bburn(?:s|ed|ing)?\s+(?:my|the|your)?\s*(?:fingers?|hands?|skin)\b",
    ),
}

# --- Negation handling -------------------------------------------------------------------------
# A trigger match is ignored only when the term is DIRECTLY negated inside its own clause:
# "no smoke", "without sparks", "not overheating", "neither smoke nor sparks", "No sparks or scorching".
# It is deliberately not a blind scan of the sentence. Anything that is not an explicit, adjacent
# negation ("Not sure if there is smoke", "No idea why there is smoke", "No power LED, and there is
# smoke") still fires, because a missed hazard is worse than an extra safety SOP.

# Clause boundaries: . , ; : ! ? newline, a spaced dash or an em dash, and the words below.
# A hyphen inside a word ("short-circuit") is not a boundary.
_CLAUSE_BOUNDARY = re.compile(
    r"[.,;:!?\n]|\s[-–]\s|—|\b(?:but|however|yet|though|although|except|and)\b", re.IGNORECASE
)
_NEGATION_CUE = r"(?:\b(?:no|not|without|neither)|\b(?:is|are|was|were|has|have)n't)"
_NEGATION_MODIFIERS = (
    r"(?:\s+(?:any|visible|obvious|noticeable|apparent|active|actual"
    r"|(?:signs?|evidence|traces?|hints?|smell|odou?r)\s+of))*"
)
# Cue (plus optional modifiers) immediately before the term.
_DIRECT_NEGATION = re.compile(rf"{_NEGATION_CUE}{_NEGATION_MODIFIERS}$", re.IGNORECASE)
# Cue plus a short negated phrase (at most 2 words), used for "or"/"nor" continuations.
_NEGATED_PHRASE = re.compile(
    rf"{_NEGATION_CUE}{_NEGATION_MODIFIERS}\s+(?!(?:sure|certain|if|whether|why|idea|clear)\b)"
    r"[\w'-]+(?:\s+[\w'-]+)?$",
    re.IGNORECASE,
)
_CONJUNCTION_TAIL = re.compile(r"\b(?:or|nor)$", re.IGNORECASE)


# Returns the part of the text before `start` that belongs to the same clause as the match.
def _clause_prefix(text: str, start: int) -> str:
    boundaries = list(_CLAUSE_BOUNDARY.finditer(text, 0, start))
    return text[boundaries[-1].end() : start] if boundaries else text[:start]


# True when the clause text before a match ends in a direct negation, or in "<negated phrase> or/nor".
def _is_negated(prefix: str) -> bool:
    text = prefix.rstrip()
    if _DIRECT_NEGATION.search(text):
        return True
    conjunction = _CONJUNCTION_TAIL.search(text)
    if conjunction is None:
        return False
    earlier = text[: conjunction.start()].rstrip()
    return bool(_NEGATED_PHRASE.search(earlier)) or _is_negated(earlier)


# Returns the names of all safety trigger patterns matched by the user report (ignoring directly negated terms).
def match_safety_triggers(user_report: str) -> tuple[str, ...]:
    """Trigger names fired by the report, in SAFETY_TRIGGER_PATTERNS order.

    A match counts unless the term is directly negated in its own clause (see the notes above).
    One un-negated occurrence is enough to fire the trigger.
    """
    return tuple(
        name
        for name, pattern in SAFETY_TRIGGER_PATTERNS.items()
        if any(not _is_negated(_clause_prefix(user_report, m.start())) for m in pattern.finditer(user_report))
    )

# Returns eligible SAFETY_SOP catalog entries whose triggers overlap the fired triggers.
def safety_docs_for_triggers(triggers: tuple[str, ...], catalog: Catalog) -> tuple[CatalogEntry, ...]:
    """Eligible SAFETY_SOP entries whose triggers intersect the fired ones, in catalog order."""
    fired = set(triggers)
    return tuple(doc for doc in catalog.by_type("SAFETY_SOP", eligible_only=True) if fired & set(doc.triggers))


# ==============================================================================
# Retrieval plan
# ==============================================================================

# Immutable output bundle describing all documents to load, part resolutions, and audit metadata for a run.
@dataclass(frozen=True)
class RetrievalPlan:
    """What to load for one run. `part_resolutions` and `loaded_doc_ids` fit the v2 result envelopes."""

    safety_docs: tuple[CatalogEntry, ...]
    playbook_docs: tuple[CatalogEntry, ...]
    datasheet_docs: tuple[CatalogEntry, ...]
    part_resolutions: tuple[PartResolution, ...]
    loaded_doc_ids: tuple[str, ...]
    triggered_safety_rules: tuple[str, ...]
    ignored_router_doc_ids: tuple[str, ...]

# Deduplicates a list of strings case-insensitively while preserving first-seen order.
def _dedupe_casefold(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item.casefold() not in seen:
            seen.add(item.casefold())
            result.append(item)
    return result

# Maps an ineligible CatalogEntry's reason to the matching LoadStatus literal or raises ValueError.
def _ineligible_status(entry: CatalogEntry) -> LoadStatus:
    status = f"INELIGIBLE_{entry.ineligible_reason}"
    if status not in get_args(LoadStatus):
        raise ValueError(f"{entry.doc_id}: ineligible_reason {entry.ineligible_reason!r} has no LoadStatus.")
    return status  # type: ignore[return-value]

# Deduplicates and partitions Router-picked doc_ids into safety, playbook, datasheet, and ignored lists.
def _split_router_ids(
    router_doc_ids: tuple[str, ...], catalog: Catalog
) -> tuple[list[CatalogEntry], list[CatalogEntry], list[CatalogEntry], list[str]]:
    """(safety, playbooks, datasheets, ignored) from the Router's picks, each de-duplicated in order."""
    safety: list[CatalogEntry] = []
    playbooks: list[CatalogEntry] = []
    datasheets: list[CatalogEntry] = []
    ignored: list[str] = []
    seen: set[str] = set()
    for doc_id in router_doc_ids:
        if doc_id in seen:
            continue
        seen.add(doc_id)
        entry = catalog.get(doc_id)
        if entry is None or (not entry.eligible and entry.doc_type != "DATASHEET"):
            ignored.append(doc_id)
        elif entry.doc_type == "SAFETY_SOP":
            safety.append(entry)
        elif entry.doc_type == "PLAYBOOK":
            playbooks.append(entry)
        else:
            datasheets.append(entry)
    return safety, playbooks, datasheets, ignored

# Combines deterministic matches with Router picks, enforces document budgets, and builds the final RetrievalPlan.
def build_retrieval_plan(
    user_report: str,
    catalog: Catalog,
    router_doc_ids: tuple[str, ...] | list[str] = (),
    router_mentioned_parts: tuple[str, ...] | list[str] = (),
    max_playbooks: int = DEFAULT_MAX_PLAYBOOKS,
    max_datasheets: int = DEFAULT_MAX_DATASHEETS,
) -> RetrievalPlan:
    """Union the deterministic matches with the Router's picks and apply the budgets.

    Safety SOPs are uncapped (deterministic matches plus Router picks). Playbooks keep
    Router order up to `max_playbooks`. Datasheets are budgeted by `max_datasheets`; only
    an eligible, distinct document consumes a slot.

    A Router-picked DATASHEET is honoured only when `lookup_part` matched its doc_id for at
    least one candidate part (Router-mentioned or found in the report text). Verified, eligible
    Router datasheets are served first, in Router order. Any other Router DATASHEET is added to
    `ignored_router_doc_ids`: it is never loaded and never gets a synthesized `PartResolution`.
    """
    if max_playbooks < 0 or max_datasheets < 0:
        raise ValueError("max_playbooks and max_datasheets must be non-negative.")

    router_safety, router_playbooks, router_datasheets, ignored = _split_router_ids(
        tuple(router_doc_ids), catalog
    )

    # Safety: deterministic matches first, then any extra Router picks.
    triggered = match_safety_triggers(user_report)
    safety_docs = list(safety_docs_for_triggers(triggered, catalog))
    safety_docs += [doc for doc in router_safety if doc not in safety_docs]

    playbook_docs = router_playbooks[:max_playbooks]

    # Parts: Router-mentioned first (Router priority), then catalog terms found in the text.
    mentioned = [part.strip() for part in router_mentioned_parts if part.strip()]
    candidates = _dedupe_casefold(mentioned + list(extract_catalog_parts_from_text(user_report, catalog)))

    # A Router datasheet counts only if lookup_part matched it for some candidate part.
    matches = {part: lookup_part(part, catalog) for part in candidates}
    verified_ids = {m.entry.doc_id for m in matches.values() if m is not None}
    for doc in router_datasheets:
        if doc.doc_id not in verified_ids and doc.doc_id not in ignored:
            ignored.append(doc.doc_id)

    # Verified, eligible Router datasheets win the budget first, in Router order. Mentioned
    # parts that resolve to them later keep their real text and variant details.
    datasheet_docs: list[CatalogEntry] = [
        doc for doc in router_datasheets if doc.eligible and doc.doc_id in verified_ids
    ][:max_datasheets]
    resolutions: list[PartResolution] = []


    # This is a closure (an inner function) with direct access to datasheet_docs, resolutions, and max_datasheets from 
    # the outer function. It determines the LoadStatus in order.
    def resolve(mentioned_part: str, entry: CatalogEntry | None, details: str | None) -> None:
        if entry is None:
            status: LoadStatus = "NOT_IN_CATALOG"
        elif not entry.eligible:
            status = _ineligible_status(entry)
        elif entry in datasheet_docs:
            status = "LOADED"  # same document already loaded: shares its slot
        elif len(datasheet_docs) < max_datasheets:
            datasheet_docs.append(entry)
            status = "LOADED"
        else:
            status = "DROPPED_BY_BUDGET"
        resolutions.append(
            PartResolution(
                mentioned_part=mentioned_part,
                load_status=status,
                matched_doc_id=entry.doc_id if entry else None,
                missing_variant_details=details,
            )
        )

    for part in candidates:
        match = matches[part]
        resolve(part, match.entry if match else None, match.missing_variant_details if match else None)

    loaded: list[str] = []
    for doc in (*safety_docs, *playbook_docs, *datasheet_docs):
        if doc.doc_id not in loaded:
            loaded.append(doc.doc_id)

    return RetrievalPlan(
        safety_docs=tuple(safety_docs),
        playbook_docs=tuple(playbook_docs),
        datasheet_docs=tuple(datasheet_docs),
        part_resolutions=tuple(resolutions),
        loaded_doc_ids=tuple(loaded),
        triggered_safety_rules=triggered,
        ignored_router_doc_ids=tuple(ignored),
    )
