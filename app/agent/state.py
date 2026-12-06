"""State carried through the graph. Everything stored here is plain/JSON-safe after the collect step,
so a checkpointer can persist it later (Phase 3)."""
import operator
from typing import Annotated, Any, TypedDict


class AgentState(TypedDict, total=False):
    # inputs
    description: str
    start: Any                      # datetime (requested range)
    end: Any

    # baseline evidence (same keys as investigator.evidence.collect_evidence, JSON-safe)
    period: dict
    evidence: dict

    # agent loop
    attempt: int                    # 1-based
    tool_calls_used: int            # resets on every new attempt (per-attempt budget)
    total_tool_calls: int           # never resets (whole-run budget)
    scope: dict                     # time hint taken from the description, if any
    next_action: dict               # last NextAction chosen by the LLM
    observations: Annotated[list, operator.add]   # tool results, kept across attempts

    # human review (only used when the run was started with review on)
    human_review: bool
    review: dict                    # the human's decision record, set by await_review

    # outcome of the latest attempt
    hypothesis: dict
    verification: dict
    attempts_log: Annotated[list, operator.add]   # same shape as the old pipeline's "attempts"
    llm_failed: bool                # True only while an LLM error is being routed to fallback; cleared on success/revise
    fallback_reason: str            # why fallback ran: llm_error:<node>:<ExcType> | verify_failed | verify_error | ...

    # bookkeeping
    steps: Annotated[list, operator.add]          # ordered events for traces and evaluation
    result: dict                                  # final result, same shape as investigate()
