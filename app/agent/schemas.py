"""Pydantic models the LLM fills in (structured output).

Every field is required and has no default on purpose: that keeps the JSON schema simple,
which is the safest shape for OpenAI-compatible endpoints. Unused fields are sent as
"" or 0 and dropped later by tools.build_args().
"""
from typing import Literal

from pydantic import BaseModel, Field


class Hypothesis(BaseModel):
    """The root cause of the incident."""

    root_cause_service: str = Field(description="Service name, exactly as it appears in the evidence.")
    root_cause_error_type: str = Field(description="Error type, exactly as it appears in the evidence.")
    explanation: str = Field(description="2-4 sentences using numbers from the evidence.")
    propagation_path: list[str] = Field(description="Service names in the order the failure spread.")
    confidence: float = Field(ge=0, le=1, description="Confidence between 0 and 1.")


class NextAction(BaseModel):
    """The next step of the investigation: call exactly one tool, or finish."""

    thought: str = Field(
        description="One short sentence explaining why this step."
    )

    action: Literal[
        "get_error_groups",
        "search_logs",
        "trace_request",
        "compare_windows",
        "latency_by_service",
        "finish",
    ]

    service: str = ""
    level: str = ""
    error_type: str = ""
    text: str = ""
    request_id: str = ""
    minutes_before: int = 0
    limit: int = 100