from typing import Literal
from pydantic import BaseModel, Field


class TriageResult(BaseModel):
    category: Literal[
        "POWER",
        "THERMAL",
        "COMMUNICATION",
        "MEMORY",
        "FIRMWARE",
        "MECHANICAL",
        "OTHER",
    ] = Field(description="Primary hardware failure domain.")
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = Field(
        description="Operational impact and urgency of the issue."
    )
    confidence: Literal["HIGH", "MEDIUM", "LOW"] = Field(
        description="Confidence level based on the evidence provided."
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