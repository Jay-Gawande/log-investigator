"""Pydantic models the LLM fills in (structured output).

Every field is required and has no default on purpose: that keeps the JSON schema simple,
which is the safest shape for OpenAI-compatible endpoints. Unused fields are sent as
"" or 0 and dropped later by tools.build_args().

Validators here NORMALISE harmless mistakes (98 instead of 0.98, a huge limit) instead of rejecting
them: a rejected reply sends the whole run to the rule-based fallback.
"""
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_LIMIT = 500
MAX_LOOKBACK = 1440  # minutes; the tools clamp further to what they allow


def _to_number(v):
    """Best-effort float; returns the input unchanged when it is not numeric (pydantic then reports it)."""
    if isinstance(v, str):
        v = v.strip().rstrip("%").strip()
    try:
        return float(v)
    except (TypeError, ValueError):
        return v


class Hypothesis(BaseModel):
    """The root cause of the incident."""

    root_cause_service: str = Field(description="Service name, exactly as it appears in the evidence.")
    root_cause_error_type: str = Field(description="Error type, exactly as it appears in the evidence.")
    explanation: str = Field(description="2-4 sentences using numbers from the evidence.")
    propagation_path: list[str] = Field(description="Service names in the order the failure spread.")
    confidence: float = Field(ge=0, le=1, description="Confidence between 0 and 1 (e.g. 0.95, not 95).")

    @field_validator("confidence", mode="before")
    @classmethod
    def _normalize_confidence(cls, v):
        """98 / "98%" -> 0.98. Only 1 < v <= 100 is rescaled; anything larger still fails the ge/le check."""
        v = _to_number(v)
        if isinstance(v, float) and 1.0 < v <= 100.0:
            v = v / 100.0
        return v

    @model_validator(mode="after")
    def _root_cause_in_path(self):
        """The path must start from the root cause. Prepend it when the model left it out or the path is empty."""
        if self.root_cause_service not in self.propagation_path:
            self.propagation_path = [self.root_cause_service, *self.propagation_path]
        return self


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

    @field_validator("limit", "minutes_before", mode="before")
    @classmethod
    def _clamp_numbers(cls, v, info):
        """0 means 'unused' (build_args drops it). Negative or huge values are clamped, not rejected."""
        v = _to_number(v)
        if not isinstance(v, (int, float)):
            return v
        top = MAX_LIMIT if info.field_name == "limit" else MAX_LOOKBACK
        return max(0, min(top, int(v)))
