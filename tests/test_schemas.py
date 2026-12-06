import pytest
from pydantic import ValidationError

from src.schemas import TriageResult
#this file is the checking package of the Data Contract
#Its purpose is to verify that the TriageResult class in src/schemas.py 
#actually enforces all the cleaning and validation rules you wrote:
#stripping extra whitespace, normalizing empty fields where allowed, removing duplicates,
#and raising a ValidationError whenever a malformed or partial output is received.

def test_valid_payload_is_preserved(valid_payload):
    result = TriageResult(**valid_payload)

    assert result.category == "POWER"
    assert result.secondary_categories == ["THERMAL"]
    assert result.severity == "HIGH"
    assert result.confidence == "MEDIUM"
    assert result.safety_warning is None
    assert result.root_cause_hypothesis == valid_payload["root_cause_hypothesis"]
    assert result.recommended_actions == valid_payload["recommended_actions"]
    assert result.missing_info == valid_payload["missing_info"]
#Ensures that when a single complete, valid input is passed to TriageResult, 
# none of the validators in schemas.py accidentally corrupt, drop, or alter the values on the way out.

# --- root_cause_hypothesis ---

def test_hypothesis_is_stripped(valid_payload):
    valid_payload["root_cause_hypothesis"] = "  Cold solder joint on U5.  \n"
    assert TriageResult(**valid_payload).root_cause_hypothesis == "Cold solder joint on U5."

# @pytest.mark.parametrize is a pytest "duplication" mechanism that lets you write a single test logic
# and run it automatically on a list of different inputs — as if you had written a separate def test_...function for each input.
@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_hypothesis_is_rejected(valid_payload, blank):
    valid_payload["root_cause_hypothesis"] = blank
    with pytest.raises(ValidationError):
        TriageResult(**valid_payload)


# --- safety_warning ---

@pytest.mark.parametrize("blank", ["", "   ", "\n"])
def test_blank_safety_warning_becomes_none(valid_payload, blank):
    valid_payload["safety_warning"] = blank
    assert TriageResult(**valid_payload).safety_warning is None


def test_none_safety_warning_stays_none(valid_payload):
    valid_payload["safety_warning"] = None
    assert TriageResult(**valid_payload).safety_warning is None


def test_safety_warning_text_is_stripped(valid_payload):
    valid_payload["safety_warning"] = "  Power off before inspection.  "
    assert TriageResult(**valid_payload).safety_warning == "Power off before inspection."


# --- recommended_actions ---

def test_actions_are_stripped_and_blanks_dropped_in_order(valid_payload):
    valid_payload["recommended_actions"] = ["  Power off  ", "", "   ", " Inspect board"]
    result = TriageResult(**valid_payload)
    assert result.recommended_actions == ["Power off", "Inspect board"]


@pytest.mark.parametrize("actions", [[], [""], ["   ", "\n"]])
def test_empty_or_all_blank_actions_are_rejected(valid_payload, actions):
    valid_payload["recommended_actions"] = actions
    with pytest.raises(ValidationError):
        TriageResult(**valid_payload)


# --- missing_info ---

def test_missing_info_is_stripped_and_blanks_dropped(valid_payload):
    valid_payload["missing_info"] = ["  Scope capture ", "", "   "]
    assert TriageResult(**valid_payload).missing_info == ["Scope capture"]


def test_empty_missing_info_is_allowed(valid_payload):
    valid_payload["missing_info"] = []
    assert TriageResult(**valid_payload).missing_info == []


# --- secondary_categories ---

def test_secondary_duplicates_are_removed_keeping_order(valid_payload):
    valid_payload["secondary_categories"] = ["THERMAL", "MEMORY", "THERMAL"]
    assert TriageResult(**valid_payload).secondary_categories == ["THERMAL", "MEMORY"]


def test_primary_category_is_removed_from_secondary(valid_payload):
    valid_payload["category"] = "POWER"
    valid_payload["secondary_categories"] = ["POWER", "THERMAL"]
    assert TriageResult(**valid_payload).secondary_categories == ["THERMAL"]


def test_empty_secondary_categories_is_allowed(valid_payload):
    valid_payload["secondary_categories"] = []
    assert TriageResult(**valid_payload).secondary_categories == []


# --- invalid literals ---

@pytest.mark.parametrize(
    "field, bad_value",
    [
        ("category", "ELECTRICAL"),
        ("category", "power"),
        ("secondary_categories", ["NOT_A_CATEGORY"]),
        ("severity", "SEVERE"),
        ("confidence", "VERY_HIGH"),
    ],
)
def test_invalid_literal_is_rejected(valid_payload, field, bad_value):
    valid_payload[field] = bad_value
    with pytest.raises(ValidationError):
        TriageResult(**valid_payload)


# --- missing required fields ---

REQUIRED_FIELDS = [
    "category",
    "secondary_categories",
    "severity",
    "confidence",
    "safety_warning",
    "root_cause_hypothesis",
    "recommended_actions",
    "missing_info",
]


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
def test_missing_required_field_is_rejected(valid_payload, field):
    del valid_payload[field]
    with pytest.raises(ValidationError):
        TriageResult(**valid_payload)
