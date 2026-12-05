import { describe, expect, it } from "vitest";
import { parseSse } from "@/lib/sse";

describe("parseSse", () => {
  it("returns complete events and keeps the unfinished rest", () => {
    const out = parseSse('event: step\ndata: {"a":1}\n\nevent: step\ndata: {"b"');
    expect(out.events).toEqual([{ event: "step", data: { a: 1 } }]);
    expect(out.rest).toBe('event: step\ndata: {"b"');
  });

  it("continues from the rest when the next chunk arrives", () => {
    const first = parseSse('event: step\ndata: {"a":1}\n\nevent: result\nda');
    const second = parseSse(first.rest + 'ta: {"ok":true}\n\n');
    expect(second.events).toEqual([{ event: "result", data: { ok: true } }]);
    expect(second.rest).toBe("");
  });

  it("handles CRLF line endings", () => {
    const out = parseSse('event: step\r\ndata: {"a":1}\r\n\r\n');
    expect(out.events).toEqual([{ event: "step", data: { a: 1 } }]);
  });

  it("defaults the event name to message", () => {
    expect(parseSse('data: {"a":1}\n\n').events).toEqual([{ event: "message", data: { a: 1 } }]);
  });

  it("skips malformed JSON and keeps going", () => {
    const out = parseSse('event: step\ndata: {oops\n\nevent: step\ndata: {"a":1}\n\n');
    expect(out.events).toEqual([{ event: "step", data: { a: 1 } }]);
  });
});
