"""Entry point of the agent. Returns the same shape as investigator.pipeline.investigate(),
plus an "agent" key with the engine name, counters and the ordered steps."""
from ..config import AGENT_MAX_ATTEMPTS, AGENT_MAX_TOOL_CALLS
from ..investigator.pipeline import to_jsonable
from .graph import get_graph, get_persistent_graph


def _recursion_limit() -> int:
    # per attempt: plan + run_tool for each tool call, a final plan, propose, verify, revise
    per_attempt = AGENT_MAX_TOOL_CALLS * 2 + 8
    return per_attempt * AGENT_MAX_ATTEMPTS + 10


def initial_state(description, start, end, human_review=False) -> dict:
    state = {
        "description": description,
        "start": start,
        "end": end,
        "attempts_log": [],
        "observations": [],
        "steps": [],
        "llm_failed": False,
        "human_review": bool(human_review),  # True: the run pauses in await_review when its answer is uncertain
    }
    return state


def run_config(thread_id=None) -> dict:
    config = {"recursion_limit": _recursion_limit()}
    if thread_id:
        config["configurable"] = {"thread_id": thread_id}
    return config


def agent_summary(steps) -> dict:
    return {
        "engine": "langgraph",
        "tool_calls": sum(1 for s in steps if s["node"] == "run_tool"),
        "llm_calls": sum(1 for s in steps if s["node"] in ("plan", "propose") and s.get("llm_ms") is not None),
        "steps": steps,
    }


def build_response(values, thread_id=None) -> dict:
    """Final result + agent summary, from a final or stored graph state."""
    result = dict(values["result"])
    result["agent"] = agent_summary(to_jsonable(values.get("steps", [])))
    if thread_id:
        result["investigation_id"] = thread_id
    return result


def investigate_agent(description, start, end, thread_id=None):
    """Run the LangGraph agent: incident -> report data (same keys as investigate()).
    With a thread_id the run is stored (SQLite) and can be read back with load_investigation()."""
    graph = get_persistent_graph() if thread_id else get_graph()
    final = graph.invoke(initial_state(description, start, end), config=run_config(thread_id))
    return build_response(final, thread_id)


def _pending_review(snapshot, thread_id):
    """What a paused run is waiting for (the payload of its interrupt), or None."""
    for task in getattr(snapshot, "tasks", None) or ():
        for item in getattr(task, "interrupts", None) or ():
            return {"investigation_id": thread_id, **item.value}
    return None


def load_investigation(thread_id):
    """A stored run, or None when the id is unknown. "review" is set while the run waits for a human."""
    snapshot = get_persistent_graph().get_state({"configurable": {"thread_id": thread_id}})
    values = snapshot.values
    if not values:
        return None
    return {
        "investigation_id": thread_id,
        "done": not snapshot.next,
        "result": build_response(values, thread_id) if values.get("result") else None,
        "steps": to_jsonable(values.get("steps", [])),
        "review": _pending_review(snapshot, thread_id),
    }