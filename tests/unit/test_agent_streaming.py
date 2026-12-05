"""SSE streaming, review pauses and stored investigations, with a fake graph (no database, no LLM, no SQLite)."""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langgraph.types import Command

import app.main as main
from app.agent import runner, streaming

ID = "123e4567-e89b-12d3-a456-426614174000"
PAYLOAD = {
    "description": "Users reported failures around 2 PM",
    "start": "2026-10-01T00:00:00",
    "end": "2026-10-01T23:59:59",
}

UPDATES = [
    {"collect": {"steps": [{"node": "collect", "note": "anomalous period"}]}},
    {"run_tool": {"steps": [{"node": "run_tool", "tool": "compare_windows", "preview": '{"marker":1}'}]}},
    {"propose": {"steps": [{"node": "propose", "hypothesis": {"root_cause_service": "db-service"}}]}},
    {"verify": {"steps": [{"node": "verify", "verification": {"verified": True}}]}},
    {"finalize": {"result": {"status": "ok"}}},          # no steps: must not produce a step event
]
FINAL_VALUES = {
    "result": {"status": "ok"},
    "steps": [{"node": "collect"}, {"node": "run_tool", "tool": "compare_windows"},
              {"node": "propose", "llm_ms": 5}],
}
REVIEW_PAYLOAD = {"reasons": ["The model's confidence is low (40%)."], "hypothesis": {"root_cause_service": "db-service"}}


class FakeGraph:
    def __init__(self, updates=(), values=None, fail=None, next_nodes=(), tasks=()):
        self.updates, self.values, self.fail = list(updates), values or {}, fail
        self.next_nodes, self.tasks = next_nodes, tasks
        self.inputs = []

    def stream(self, graph_input, config=None, stream_mode=None):
        assert stream_mode == "updates"
        assert config["configurable"]["thread_id"]
        self.inputs.append(graph_input)
        yield from self.updates
        if self.fail:
            raise self.fail

    def get_state(self, config):
        return SimpleNamespace(values=self.values, next=self.next_nodes, tasks=self.tasks)


def parse(chunks):
    """['event: x\\ndata: {...}\\n\\n', ...] -> [(name, data), ...]"""
    events = []
    for chunk in chunks:
        head, body = chunk.strip().split("\n", 1)
        assert head.startswith("event: ") and body.startswith("data: ")
        events.append((head[len("event: "):], json.loads(body[len("data: "):])))
    return events


def run_stream(graph, monkeypatch, **kwargs):
    monkeypatch.setattr(streaming, "get_persistent_graph", lambda: graph)
    return parse(streaming.stream_investigation(
        PAYLOAD["description"], "2026-10-01T00:00:00", "2026-10-01T23:59:59", thread_id=ID, **kwargs))


def test_sse_format():
    assert streaming.sse("step", {"a": 1}) == 'event: step\ndata: {"a": 1}\n\n'


def test_stream_emits_start_steps_then_result(monkeypatch):
    graph = FakeGraph(UPDATES, FINAL_VALUES)
    events = run_stream(graph, monkeypatch)

    assert [name for name, _ in events] == ["start", "step", "step", "step", "step", "result"]
    assert events[0][1] == {"investigation_id": ID}

    steps = {d["node"]: d for name, d in events if name == "step"}
    assert '"marker":1' in steps["run_tool"]["preview"]
    assert steps["propose"]["hypothesis"]["root_cause_service"] == "db-service"
    assert steps["verify"]["verification"] == {"verified": True}

    result = events[-1][1]
    assert result["status"] == "ok"
    assert result["investigation_id"] == ID
    assert result["agent"]["tool_calls"] == 1
    assert result["agent"]["llm_calls"] == 1


def test_stream_asks_for_review_only_when_requested(monkeypatch):
    graph = FakeGraph(UPDATES[:1], FINAL_VALUES)
    run_stream(graph, monkeypatch)
    assert graph.inputs[0]["human_review"] is False

    graph = FakeGraph(UPDATES[:1], FINAL_VALUES)
    run_stream(graph, monkeypatch, review=True)
    assert graph.inputs[0]["human_review"] is True


def test_stream_ends_with_a_review_event_when_the_run_pauses(monkeypatch):
    paused = [
        UPDATES[0],
        {"__interrupt__": (SimpleNamespace(value=REVIEW_PAYLOAD),)},
    ]
    events = run_stream(FakeGraph(paused, FINAL_VALUES), monkeypatch, review=True)

    assert [name for name, _ in events] == ["start", "step", "review"]
    assert events[-1][1]["investigation_id"] == ID
    assert events[-1][1]["reasons"] == REVIEW_PAYLOAD["reasons"]


def test_resume_sends_the_decision_and_streams_the_rest(monkeypatch):
    graph = FakeGraph([{"await_review": {"steps": [{"node": "review", "decision": "approve"}]}},
                       {"finalize": {"result": {"status": "ok"}}}], FINAL_VALUES)
    monkeypatch.setattr(streaming, "get_persistent_graph", lambda: graph)

    events = parse(streaming.stream_resume(ID, {"action": "approve"}))

    assert isinstance(graph.inputs[0], Command)
    assert graph.inputs[0].resume == {"action": "approve"}
    assert [name for name, _ in events] == ["start", "step", "result"]
    assert events[1][1]["decision"] == "approve"


def test_stream_reports_a_crash_as_an_error_event(monkeypatch):
    events = run_stream(FakeGraph(UPDATES[:1], fail=RuntimeError("boom")), monkeypatch)

    assert [name for name, _ in events] == ["start", "step", "error"]
    assert "RuntimeError: boom" in events[-1][1]["message"]


def test_stream_without_a_result_is_an_error(monkeypatch):
    events = run_stream(FakeGraph(UPDATES[:1], values={"steps": []}), monkeypatch)

    assert events[-1][0] == "error"


def test_tool_preview_is_truncated():
    from app.agent import nodes

    big = {"tool": "search_logs", "output": {"lines": ["x" * 50] * 100}, "error": None}
    assert len(nodes._preview(big)) <= nodes.PREVIEW_CHARS + 3
    assert nodes._preview({"tool": "t", "output": None, "error": "ValueError: bad"}) == '{"error":"ValueError: bad"}'


# ------------------------------------------------------------------ API

@pytest.fixture
def client():
    return TestClient(main.app)


def test_stream_endpoint_is_event_stream(client, monkeypatch):
    seen = {}

    def fake(description, start, end, review=False):
        seen["review"] = review
        return iter([streaming.sse("start", {"investigation_id": ID})])

    monkeypatch.setattr(main, "stream_investigation", fake)

    r = client.post("/investigate/agent/stream", json={**PAYLOAD, "review": True})

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: start" in r.text
    assert seen["review"] is True


def test_stream_endpoint_does_not_ask_for_review_by_default(client, monkeypatch):
    seen = {}

    def fake(description, start, end, review=False):
        seen["review"] = review
        return iter([])

    monkeypatch.setattr(main, "stream_investigation", fake)
    client.post("/investigate/agent/stream", json=PAYLOAD)

    assert seen["review"] is False


def test_agent_endpoint_stores_the_run_under_a_new_id(client, monkeypatch):
    seen = {}

    def fake(description, start, end, thread_id=None):
        seen["thread_id"] = thread_id
        return {"status": "ok", "investigation_id": thread_id}

    monkeypatch.setattr(main, "investigate_agent", fake)
    r = client.post("/investigate/agent", json=PAYLOAD)

    assert r.status_code == 200
    assert r.json()["investigation_id"] == seen["thread_id"]
    assert seen["thread_id"]


def test_get_investigation_returns_the_stored_run(client, monkeypatch):
    stored = {"investigation_id": ID, "done": True, "result": {"status": "ok"}, "steps": [], "review": None}
    monkeypatch.setattr(main, "load_investigation", lambda i: stored)

    r = client.get(f"/investigations/{ID}")

    assert r.status_code == 200
    assert r.json() == stored


def test_get_investigation_unknown_id_is_404(client, monkeypatch):
    monkeypatch.setattr(main, "load_investigation", lambda i: None)
    assert client.get(f"/investigations/{ID}").status_code == 404


def test_get_investigation_rejects_a_non_uuid(client):
    assert client.get("/investigations/not-a-uuid").status_code == 422


# ------------------------------------------------------------------ resume endpoint

WAITING = {"investigation_id": ID, "done": False, "result": None, "steps": [], "review": REVIEW_PAYLOAD}


def test_resume_streams_the_rest_of_the_run(client, monkeypatch):
    seen = {}

    def fake(investigation_id, decision):
        seen.update(id=investigation_id, decision=decision)
        return iter([streaming.sse("start", {"investigation_id": investigation_id})])

    monkeypatch.setattr(main, "load_investigation", lambda i: WAITING)
    monkeypatch.setattr(main, "stream_resume", fake)

    body = {"action": "override", "service": "auth-service", "error_type": "AUTH_FAILED", "note": "seen before"}
    r = client.post(f"/investigations/{ID}/resume", json=body)

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert seen["id"] == ID
    assert seen["decision"]["action"] == "override"
    assert seen["decision"]["service"] == "auth-service"


def test_resume_unknown_investigation_is_404(client, monkeypatch):
    monkeypatch.setattr(main, "load_investigation", lambda i: None)
    assert client.post(f"/investigations/{ID}/resume", json={"action": "approve"}).status_code == 404


def test_resume_a_run_that_is_not_waiting_is_409(client, monkeypatch):
    monkeypatch.setattr(main, "load_investigation", lambda i: {**WAITING, "done": True, "review": None})
    assert client.post(f"/investigations/{ID}/resume", json={"action": "approve"}).status_code == 409


def test_resume_override_needs_a_service_and_error_type(client, monkeypatch):
    monkeypatch.setattr(main, "load_investigation", lambda i: WAITING)
    r = client.post(f"/investigations/{ID}/resume", json={"action": "override", "service": "db-service"})
    assert r.status_code == 422


def test_resume_rejects_an_unknown_action(client, monkeypatch):
    monkeypatch.setattr(main, "load_investigation", lambda i: WAITING)
    assert client.post(f"/investigations/{ID}/resume", json={"action": "delete"}).status_code == 422


def test_resume_rejects_a_non_uuid(client):
    assert client.post("/investigations/nope/resume", json={"action": "approve"}).status_code == 422


# ------------------------------------------------------------------ runner helpers

def test_load_investigation_reads_the_checkpoint(monkeypatch):
    graph = FakeGraph(values=FINAL_VALUES)
    monkeypatch.setattr(runner, "get_persistent_graph", lambda: graph)

    stored = runner.load_investigation(ID)

    assert stored["investigation_id"] == ID
    assert stored["done"] is True
    assert stored["review"] is None
    assert stored["result"]["status"] == "ok"
    assert stored["result"]["agent"]["tool_calls"] == 1


def test_load_investigation_shows_a_pending_review(monkeypatch):
    tasks = (SimpleNamespace(interrupts=(SimpleNamespace(value=REVIEW_PAYLOAD),)),)
    graph = FakeGraph(values={"steps": [{"node": "collect"}]}, next_nodes=("await_review",), tasks=tasks)
    monkeypatch.setattr(runner, "get_persistent_graph", lambda: graph)

    stored = runner.load_investigation(ID)

    assert stored["done"] is False
    assert stored["result"] is None
    assert stored["review"]["investigation_id"] == ID
    assert stored["review"]["reasons"] == REVIEW_PAYLOAD["reasons"]


def test_load_investigation_unknown_thread_is_none(monkeypatch):
    monkeypatch.setattr(runner, "get_persistent_graph", lambda: FakeGraph(values={}))
    assert runner.load_investigation(ID) is None
