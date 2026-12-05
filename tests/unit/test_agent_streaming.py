"""SSE streaming and stored investigations, with a fake graph (no database, no LLM, no SQLite)."""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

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
    {"run_tool": {
        "steps": [{"node": "run_tool", "tool": "compare_windows"}],
        "observations": [{"tool": "compare_windows", "output": {"marker": 1}, "error": None}],
    }},
    {"propose": {
        "steps": [{"node": "propose"}],
        "hypothesis": {"root_cause_service": "db-service"},
    }},
    {"verify": {"steps": [{"node": "verify"}], "verification": {"verified": True}}},
    {"finalize": {"result": {"status": "ok"}}},          # no steps: must not produce a step event
]
FINAL_VALUES = {
    "result": {"status": "ok"},
    "steps": [{"node": "collect"}, {"node": "run_tool", "tool": "compare_windows"},
              {"node": "propose", "llm_ms": 5}],
}


class FakeGraph:
    def __init__(self, updates=(), values=None, fail=None):
        self.updates, self.values, self.fail = list(updates), values or {}, fail

    def stream(self, state, config=None, stream_mode=None):
        assert stream_mode == "updates"
        assert config["configurable"]["thread_id"]
        assert state["description"] == PAYLOAD["description"]
        yield from self.updates
        if self.fail:
            raise self.fail

    def get_state(self, config):
        return SimpleNamespace(values=self.values, next=())


def parse(chunks):
    """['event: x\\ndata: {...}\\n\\n', ...] -> [(name, data), ...]"""
    events = []
    for chunk in chunks:
        head, body = chunk.strip().split("\n", 1)
        assert head.startswith("event: ") and body.startswith("data: ")
        events.append((head[len("event: "):], json.loads(body[len("data: "):])))
    return events


def run_stream(graph, monkeypatch):
    monkeypatch.setattr(streaming, "get_persistent_graph", lambda: graph)
    return parse(streaming.stream_investigation(
        PAYLOAD["description"], "2026-10-01T00:00:00", "2026-10-01T23:59:59", thread_id=ID))


def test_sse_format():
    assert streaming.sse("step", {"a": 1}) == 'event: step\ndata: {"a": 1}\n\n'


def test_stream_emits_start_steps_then_result(monkeypatch):
    events = run_stream(FakeGraph(UPDATES, FINAL_VALUES), monkeypatch)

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


def test_stream_reports_a_crash_as_an_error_event(monkeypatch):
    events = run_stream(FakeGraph(UPDATES[:1], fail=RuntimeError("boom")), monkeypatch)

    assert [name for name, _ in events] == ["start", "step", "error"]
    assert "RuntimeError: boom" in events[-1][1]["message"]


def test_stream_without_a_result_is_an_error(monkeypatch):
    events = run_stream(FakeGraph(UPDATES[:1], values={"steps": []}), monkeypatch)

    assert events[-1][0] == "error"


def test_preview_is_truncated():
    big = {"tool": "search_logs", "output": {"lines": ["x" * 50] * 100}, "error": None}
    assert len(streaming._preview(big)) <= streaming.PREVIEW_CHARS + 3


# ------------------------------------------------------------------ API

@pytest.fixture
def client():
    return TestClient(main.app)


def test_stream_endpoint_is_event_stream(client, monkeypatch):
    monkeypatch.setattr(main, "stream_investigation",
                        lambda d, s, e: iter([streaming.sse("start", {"investigation_id": ID})]))

    r = client.post("/investigate/agent/stream", json=PAYLOAD)

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: start" in r.text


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
    stored = {"investigation_id": ID, "done": True, "result": {"status": "ok"}, "steps": []}
    monkeypatch.setattr(main, "load_investigation", lambda i: stored)

    r = client.get(f"/investigations/{ID}")

    assert r.status_code == 200
    assert r.json() == stored


def test_get_investigation_unknown_id_is_404(client, monkeypatch):
    monkeypatch.setattr(main, "load_investigation", lambda i: None)
    assert client.get(f"/investigations/{ID}").status_code == 404


def test_get_investigation_rejects_a_non_uuid(client):
    assert client.get("/investigations/not-a-uuid").status_code == 422


# ------------------------------------------------------------------ runner helpers

def test_load_investigation_reads_the_checkpoint(monkeypatch):
    graph = FakeGraph(values=FINAL_VALUES)
    monkeypatch.setattr(runner, "get_persistent_graph", lambda: graph)

    stored = runner.load_investigation(ID)

    assert stored["investigation_id"] == ID
    assert stored["done"] is True
    assert stored["result"]["status"] == "ok"
    assert stored["result"]["agent"]["tool_calls"] == 1


def test_load_investigation_unknown_thread_is_none(monkeypatch):
    monkeypatch.setattr(runner, "get_persistent_graph", lambda: FakeGraph(values={}))
    assert runner.load_investigation(ID) is None
