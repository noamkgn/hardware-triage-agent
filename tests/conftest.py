import os

import pytest

# בבדיקות היחידה האלה אנחנו לא בודקים אם הסוכן יודע לאבחן תקלות חומרה שונות
# בשביל זה נבנה בהמשך את שכבת האיוולס עם עשרות תקלות מגוונות ואמיתיות
# כאן אנחנו בודקים רק את "הצנרת" של הקוד
# src/config.py raises if OPENAI_API_KEY is missing, and src/agent.py builds an
# OpenAI client at import time. A dummy key lets the offline tests import both
# modules without a real .env. It must be set before any `src` import.
os.environ.setdefault("OPENAI_API_KEY", "test-key-not-real")


@pytest.fixture
def valid_payload() -> dict:
    """A fresh, valid TriageResult payload; tests mutate their own copy."""
    return {
        "category": "POWER",
        "secondary_categories": ["THERMAL"],
        "severity": "HIGH",
        "confidence": "MEDIUM",
        "safety_warning": None,
        "root_cause_hypothesis": "Voltage regulator output sags under load.",
        "recommended_actions": [
            "Measure the 3V3 rail with a scope under load.",
            "Inspect the regulator for overheating.",
        ],
        "missing_info": ["Scope capture of the 3V3 rail"],
    }
