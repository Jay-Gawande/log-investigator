"""Server-Sent Events for the agent: one event per graph step, then the final result.

Event types (each is "event: <name>\\ndata: <json>\\n\\n"):
    start   {"investigation_id": "..."}
    step    one agent step, exactly as stored in the run (node, at, ... and, where the node has them:
            preview, hypothesis, verification)
    review  the run is paused and needs a human decision (see POST /investigations/{id}/resume);
            the stream ends after it
    result  the final result, same shape as POST /investigate/agent
    error   {"message": "..."}  (the stream ends after it)

The graph runs with a checkpointer, so every run is stored under its investigation_id and can be
read back later with GET /investigations/{id}, also while it waits for a review.
"""
import json
import uuid

from langgraph.types import Command

from ..investigator.pipeline import to_jsonable
from .graph import get_persistent_graph
from .runner import build_response, initial_state, run_config

INTERRUPT_KEY = "__interrupt__"


def sse(event: str, data) -> str:
    """Format one Server-Sent Event."""
    return f"event: {event}\ndata: {json.dumps(to_jsonable(data), default=str)}\n\n"


def _run(graph, graph_input, config, thread_id):
    """Run or resume the graph and report what happens. Shared by a first run and a resume."""
    try:
        for update in graph.stream(graph_input, config=config, stream_mode="updates"):
            for node, delta in update.items():
                if node == INTERRUPT_KEY:
                    # the run is paused: tell the client what the human has to decide, then stop
                    yield sse("review", {"investigation_id": thread_id, **delta[0].value})
                    return
                if not isinstance(delta, dict):
                    continue
                for step in delta.get("steps", []):
                    yield sse("step", step)

        values = graph.get_state(config).values
        if not values.get("result"):
            yield sse("error", {"message": "the investigation ended without a result"})
            return
        yield sse("result", build_response(values, thread_id))
    except Exception as ex:  # noqa: BLE001 - tell the client, then end the stream
        yield sse("error", {"message": f"{type(ex).__name__}: {ex}"})


def stream_investigation(description, start, end, thread_id=None, review=False):
    """Generator of SSE strings. With review=True the run pauses when its answer is uncertain."""
    thread_id = thread_id or str(uuid.uuid4())
    yield sse("start", {"investigation_id": thread_id})
    yield from _run(
        get_persistent_graph(),
        initial_state(description, start, end, human_review=review),
        run_config(thread_id),
        thread_id,
    )


def stream_resume(thread_id, decision):
    """Continue a paused run with the human's decision. Streams the same events as a first run."""
    yield sse("start", {"investigation_id": thread_id})
    yield from _run(get_persistent_graph(), Command(resume=decision), run_config(thread_id), thread_id)
