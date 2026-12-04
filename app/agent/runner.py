"""Entry point of the agent. Returns the same shape as investigator.pipeline.investigate(),
plus an "agent" key with the engine name, counters and the ordered steps."""
from ..config import AGENT_MAX_ATTEMPTS, AGENT_MAX_TOOL_CALLS
from ..investigator.pipeline import to_jsonable
from .graph import get_graph


def _recursion_limit() -> int:
    # per attempt: plan + run_tool for each tool call, a final plan, propose, verify, revise
    per_attempt = AGENT_MAX_TOOL_CALLS * 2 + 8
    return per_attempt * AGENT_MAX_ATTEMPTS + 10


def investigate_agent(description, start, end):
    """Run the LangGraph agent: incident -> report data (same keys as investigate())."""
    final = get_graph().invoke(
        {
            "description": description,
            "start": start,
            "end": end,
            "attempts_log": [],
            "observations": [],
            "steps": [],
            "llm_failed": False,
        },
        config={"recursion_limit": _recursion_limit()},
    )
    

    result = final["result"]
    steps = to_jsonable(final.get("steps", []))
    result["agent"] = {
        "engine": "langgraph",
        "tool_calls": sum(1 for s in steps if s["node"] == "run_tool"),
        "llm_calls": sum(1 for s in steps if s["node"] in ("plan", "propose") and s.get("llm_ms") is not None),
        "steps": steps,
    }
    return result
