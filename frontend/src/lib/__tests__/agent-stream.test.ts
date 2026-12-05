import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, resumeAgentInvestigation, streamAgentInvestigation } from "@/lib/api";
import type { AgentEvent } from "@/lib/types";

const BODY = { description: "d", start: "2026-10-01T00:00:00", end: "2026-10-01T23:59:59" };

function sseResponse(chunks: string[]) {
  const enc = new TextEncoder();
  const stream = new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(enc.encode(c));
      controller.close();
    },
  });
  return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("streamAgentInvestigation", () => {
  it("delivers events in order even when an event is split across chunks", async () => {
    const text =
      'event: start\ndata: {"investigation_id":"abc"}\n\n' +
      'event: step\ndata: {"node":"collect","at":"t"}\n\n' +
      'event: result\ndata: {"status":"no_anomaly_found"}\n\n';
    vi.stubGlobal("fetch", vi.fn(async () => sseResponse([text.slice(0, 60), text.slice(60, 100), text.slice(100)])));

    const seen: AgentEvent[] = [];
    await streamAgentInvestigation(BODY, (e) => seen.push(e));

    expect(seen.map((e) => e.event)).toEqual(["start", "step", "result"]);
    expect(seen[0]).toEqual({ event: "start", data: { investigation_id: "abc" } });
  });

  it("posts the request to the streaming endpoint", async () => {
    const fn = vi.fn(async () => sseResponse([]));
    vi.stubGlobal("fetch", fn);

    await streamAgentInvestigation(BODY, () => {});

    const [url, init] = fn.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/investigate/agent/stream");
    expect(init.method).toBe("POST");
  });

  it("fails with the API's message when the request is rejected before streaming", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: "end must be after start" }), {
          status: 422,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    await expect(streamAgentInvestigation(BODY, () => {})).rejects.toBeInstanceOf(ApiError);
  });

  it("delivers a review request as the last event", async () => {
    const text =
      'event: start\ndata: {"investigation_id":"abc"}\n\n' +
      'event: review\ndata: {"investigation_id":"abc","reasons":["low"]}\n\n';
    vi.stubGlobal("fetch", vi.fn(async () => sseResponse([text])));

    const seen: AgentEvent[] = [];
    await streamAgentInvestigation(BODY, (e) => seen.push(e));

    expect(seen.map((e) => e.event)).toEqual(["start", "review"]);
  });
});

describe("resumeAgentInvestigation", () => {
  it("posts the decision to the resume endpoint and reads the rest of the run", async () => {
    const fn = vi.fn(async () =>
      sseResponse(['event: result\ndata: {"status":"no_anomaly_found"}\n\n']),
    );
    vi.stubGlobal("fetch", fn);

    const seen: AgentEvent[] = [];
    await resumeAgentInvestigation("abc", { action: "approve", note: "ok" }, (e) => seen.push(e));

    const [url, init] = fn.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/investigations/abc/resume");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ action: "approve", note: "ok" });
    expect(seen.map((e) => e.event)).toEqual(["result"]);
  });
});
