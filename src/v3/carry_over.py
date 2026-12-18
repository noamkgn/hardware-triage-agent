"""Pure carry-over rules between turns: the one active datasheet and the sticky safety state.

The catalog gate stays exactly as in v2: a datasheet is only ever attached when
`build_retrieval_plan` (which relies on `lookup_part`) verified it for a part named in the
*current* message, or when it is carried over from an earlier verified turn.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from src.v2.catalog import Catalog, CatalogEntry, RetrievalPlan
from src.v2.schemas import PartResolution
from src.v3.case_state import CaseState, CaseStateError, DatasheetDecision


@dataclass(frozen=True)
class DatasheetChoice:
    """The datasheet for this turn and the part resolutions that belong in the result envelope."""

    entry: CatalogEntry | None
    decision: DatasheetDecision
    resolutions: tuple[PartResolution, ...]
    previous_doc_id: str | None  # the datasheet attached before this turn, if any


def merge_ordered(existing: Iterable[str], new: Iterable[str]) -> list[str]:
    """Append-only union that keeps first-seen order (stable prefix for prompt caching)."""
    merged = list(existing)
    for item in new:
        if item not in merged:
            merged.append(item)
    return merged


def decide_datasheet(state: CaseState, plan: RetrievalPlan, catalog: Catalog) -> DatasheetChoice:
    """Pick the single active datasheet for this turn.

    (a) The plan loaded a datasheet: it becomes active (NEW, or KEPT when it is the same one).
        `build_retrieval_plan` already settled priority and the 1-PDF budget, as in v2.
    (b) The message names no part at all: carry the previous datasheet and its real resolution.
    (c) The message names parts but none yielded a loadable datasheet (NOT_IN_CATALOG,
        INELIGIBLE_*): the previous PDF is dropped. Losing a PDF is safe; keeping the PDF
        of a part the user moved away from is not.
    """
    previous = state.active_attachment.doc_id if state.active_attachment else None

    if plan.datasheet_docs:
        entry = plan.datasheet_docs[0]
        decision: DatasheetDecision = "KEPT" if entry.doc_id == previous else "NEW"
        return DatasheetChoice(entry, decision, plan.part_resolutions, previous)

    if not plan.part_resolutions:
        if previous is None:
            return DatasheetChoice(None, "NONE", (), None)
        entry = catalog.get(previous)
        if entry is None or entry.doc_type != "DATASHEET" or not entry.eligible:
            raise CaseStateError(f"The active datasheet {previous!r} is no longer an eligible catalog datasheet.")
        carried = (state.active_part_resolution,) if state.active_part_resolution else ()
        return DatasheetChoice(entry, "CARRIED", carried, previous)

    return DatasheetChoice(None, "CLEARED" if previous else "NONE", plan.part_resolutions, previous)


def active_resolution_for(choice: DatasheetChoice, state: CaseState) -> PartResolution | None:
    """The resolution that should be remembered as describing the attached datasheet."""
    if choice.entry is None:
        return None
    if choice.decision == "CARRIED":
        return state.active_part_resolution
    for resolution in choice.resolutions:
        if resolution.load_status == "LOADED" and resolution.matched_doc_id == choice.entry.doc_id:
            return resolution
    return None
