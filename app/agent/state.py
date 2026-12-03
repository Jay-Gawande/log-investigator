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
    tool_calls_used: int            # resets on every new attempt
    next_action: dict               # last NextAction chosen by the LLM
    observations: Annotated[list, operator.add]   # tool results, kept across attempts

    # outcome of the latest attempt
    hypothesis: dict
    verification: dict
    attempts_log: Annotated[list, operator.add]   # same shape as the old pipeline's "attempts"
    llm_failed: bool

    # bookkeeping
    steps: Annotated[list, operator.add]          # ordered events for traces and evaluation
    result: dict                                  # final result, same shape as investigate()
