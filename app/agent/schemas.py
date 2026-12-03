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

    thought: str = Field(description="One short sentence: why this step.")
    action: Literal[
        "get_error_groups",
        "search_logs",
        "trace_request",
        "compare_windows",
        "latency_by_service",
        "finish",
    ] = Field(description="Which tool to call, or 'finish' when the evidence is enough.")
    service: str = Field(description="Service filter. Empty string if unused.")
    level: str = Field(description="Log level filter (INFO, WARN or ERROR). Empty string if unused.")
    error_type: str = Field(description="Error type filter. Empty string if unused.")
    text: str = Field(description="Text that must appear in the log message. Empty string if unused.")
    request_id: str = Field(description="Request UUID for trace_request. Empty string if unused.")
    minutes_before: int = Field(description="Look-back minutes for compare_windows / latency_by_service. 0 if unused.")
    limit: int = Field(description="Maximum number of rows or groups to return. 0 if unused.")
