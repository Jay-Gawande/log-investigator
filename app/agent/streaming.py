"""Server-Sent Events for the agent: one event per graph step, then the final result.

Event types (each is "event: <name>\\ndata: <json>\\n\\n"):
    start   {"investigation_id": "..."}
    step    one agent step (node, at, ...) plus, where useful: preview | hypothesis | verification
    result  the final result, same shape as POST /investigate/agent
    error   {"message": "..."}  (the stream ends after it)

The graph runs with a checkpointer, so every run is stored under its investigation_id and can be
read back later with GET /investigations/{id}.
"""
import json
import uuid

from ..investigator.pipeline import to_jsonable
from .graph import get_persistent_graph
from .runner import build_response, initial_state, run_config

PREVIEW_CHARS = 400


def sse(event: str, data) -> str:
    """Format one Server-Sent Event."""
    return f"event: {event}\ndata: {json.dumps(to_jsonable(data), default=str)}\n\n"


def _preview(observation: dict, limit: int = PREVIEW_CHARS) -> str:
    """Short text summary of a tool result, for the live trace."""
    body = {"error": observation["error"]} if observation.get("error") else observation.get("output")
    text = json.dumps(to_jsonable(body), default=str, separators=(",", ":"))
    return text if len(text) <= limit else text[:limit] + "..."


def _decorate(node: str, delta: dict, step: dict) -> dict:
    """Attach the useful payload of a node to its step event."""
    out = dict(step)
    if node == "run_tool" and delta.get("observations"):
        out["preview"] = _preview(delta["observations"][-1])
    if node in ("propose", "fallback") and delta.get("hypothesis"):
        out["hypothesis"] = delta["hypothesis"]
    if node in ("verify", "fallback") and delta.get("verification"):
        out["verification"] = delta["verification"]
    return out


def stream_investigation(description, start, end, thread_id=None):
    """Generator of SSE strings. Runs the persistent graph and reports every step as it happens."""
    thread_id = thread_id or str(uuid.uuid4())
    graph = get_persistent_graph()
    config = run_config(thread_id)

    yield sse("start", {"investigation_id": thread_id})
    try:
        for update in graph.stream(initial_state(description, start, end), config=config,
                                   stream_mode="updates"):
            for node, delta in update.items():
                if not isinstance(delta, dict):
                    continue
                steps = delta.get("steps", [])
                for i, step in enumerate(steps):
                    yield sse("step", _decorate(node, delta, step) if i == len(steps) - 1 else step)

        values = graph.get_state(config).values
        if not values.get("result"):
            yield sse("error", {"message": "the investigation ended without a result"})
            return
        yield sse("result", build_response(values, thread_id))
    except Exception as ex:  # noqa: BLE001 - tell the client, then end the stream
        yield sse("error", {"message": f"{type(ex).__name__}: {ex}"})
