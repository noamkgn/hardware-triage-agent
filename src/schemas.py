from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator

Category = Literal[
    "POWER",
    "THERMAL",
    "COMMUNICATION",
    "MEMORY",
    "FIRMWARE",
    "MECHANICAL",
    "OTHER",
]

# מגדיר איך פלט של מודל אמור להיראות
#הקלט של הקלאס הבא הוא התשובה הגולמית מהמודל בג'ייסון,
# והפלט שלו הוא אובייקט פייתון מאומת ונקי שאפשר לסמוך עליו בקוד
class TriageResult(BaseModel):
    category: Category = Field(description="Primary hardware failure domain.")
    secondary_categories: list[Category] = Field(
        description="Up to 2 additional relevant hardware domains, if directly supported by evidence. Empty list if none."
    )
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = Field(
        description="Operational impact and urgency of the issue."
    )
    confidence: Literal["HIGH", "MEDIUM", "LOW"] = Field(
        description="Confidence level based on the evidence provided."
    )
    safety_warning: str | None = Field(
        description="Explicit warning if there is risk of electrical hazard, fire, or permanent hardware damage; otherwise null."
    )
    root_cause_hypothesis: str = Field(
        description="Concise technical hypothesis for the most likely root cause."
    )
    recommended_actions: list[str] = Field(
        description="Ordered, concrete diagnostic or mitigation steps."
    )
    missing_info: list[str] = Field(
        description="Specific measurements, logs, or checks needed to confirm the diagnosis."
    )

    # ולידטור לשדה ההשערה: מוחק רווחים מיותרים וזורק שגיאה אם המודל החזיר טקסט ריק
    @field_validator("root_cause_hypothesis")
    @classmethod
    def hypothesis_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("root_cause_hypothesis cannot be empty.")
        return cleaned

    # ולידטור לאזהרת הבטיחות: הופך מחרוזת ריקה ("") או רווחים בלבד ל-None אמיתי,
    # כדי שממשק המשתמש לא יציג בטעות תיבת אזהרה ריקה
    @field_validator("safety_warning")
    @classmethod
    def normalize_empty_safety_warning(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    # ולידטור לצעדים המומלצים: מנקה רווחים, מסנן שורות ריקות,
    # ומוודא שנשאר לפחות צעד אחד אמיתי (עוקף את המגבלה ש-OpenAI לא תומך ב-minItems)
    @field_validator("recommended_actions")
    @classmethod
    def must_have_at_least_one_action(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item.strip()]
        if not cleaned:
            raise ValueError("recommended_actions must contain at least one non-empty step.")
        return cleaned

    # ולידטור לנתונים החסרים: מנקה רווחים ומסנן פריטים ריקים מהרשימה
    # (כאן מותר שהרשימה תישאר ריקה אם לא חסר שום מידע)
    @field_validator("missing_info")
    @classmethod
    def clean_missing_info(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item.strip()]

    # ולידטור ברמת האובייקט כולו (רץ אחרי שכל השדות נטענו):
    # מסיר מ-secondary_categories כפילויות פנימיות ומוודא שהקטגוריה הראשית לא מופיעה גם כמשנית
    @model_validator(mode="after") #after all other fields have ran and the object is created
    def sanitize_secondary_categories(self) -> "TriageResult":
        seen: list[Category] = []
        for cat in self.secondary_categories:
            if cat != self.category and cat not in seen:
                seen.append(cat)
        self.secondary_categories = seen
        return self