import { describe, expect, it } from "vitest";
import { IDLE, reduceRun } from "@/lib/use-agent-investigation";
import type { AgentStep, ReviewRequest } from "@/lib/types";

const step = (node: string): AgentStep => ({ node, at: "t" });

const REVIEW: ReviewRequest = {
  investigation_id: "abc",
  reasons: ["The model's confidence is low (40%)."],
  hypothesis: {
    root_cause_service: "db-service",
    root_cause_error_type: "DB_CONNECTION_FAILED",
    confidence: 0.4,
  },
  verification: { verified: true },
  candidates: [
    {
      service: "db-service",
      error_type: "DB_CONNECTION_FAILED",
      first_seen: "t",
      occurrences: 3,
    },
  ],
};

const OK = {
  status: "no_anomaly_found" as const,
  incident: "i",
  requested_range: { start: "a", end: "b" },
};

describe("reduceRun", () => {
  it("collects steps in order and finishes with the result", () => {
    let s = reduceRun(IDLE, { type: "start" });
    s = reduceRun(s, { type: "id", id: "abc" });
    s = reduceRun(s, { type: "step", step: step("collect") });
    s = reduceRun(s, { type: "step", step: step("plan") });
    expect(s.status).toBe("running");
    expect(s.steps.map((x) => x.node)).toEqual(["collect", "plan"]);

    s = reduceRun(s, { type: "result", result: OK });
    expect(s.status).toBe("done");
    expect(s.investigationId).toBe("abc");
  });

  it("keeps the steps already received when the run fails", () => {
    let s = reduceRun(IDLE, { type: "start" });
    s = reduceRun(s, { type: "step", step: step("collect") });
    s = reduceRun(s, { type: "fail", error: new Error("boom") });
    expect(s.status).toBe("error");
    expect(s.steps).toHaveLength(1);
  });

  it("a new start clears the previous run", () => {
    let s = reduceRun(IDLE, { type: "step", step: step("collect") });
    s = reduceRun(s, { type: "start" });
    expect(s.steps).toEqual([]);
    expect(s.status).toBe("running");
  });

  it("pauses on a review request and keeps the steps", () => {
    let s = reduceRun(IDLE, { type: "start" });
    s = reduceRun(s, { type: "step", step: step("collect") });
    s = reduceRun(s, { type: "review", review: REVIEW });
    expect(s.status).toBe("review");
    expect(s.review).toEqual(REVIEW);
    expect(s.investigationId).toBe("abc");
    expect(s.steps).toHaveLength(1);
  });

  it("resuming clears the review but keeps the steps, and the result then ends the run", () => {
    let s = reduceRun(IDLE, { type: "review", review: REVIEW });
    s = reduceRun(s, { type: "step", step: step("collect") });
    s = reduceRun(s, { type: "resume" });
    expect(s.status).toBe("running");
    expect(s.review).toBeNull();
    expect(s.steps).toHaveLength(1);

    s = reduceRun(s, { type: "result", result: OK });
    expect(s.status).toBe("done");
    expect(s.review).toBeNull();
  });

  it("loading a stored run that waits for review shows the review card", () => {
    const s = reduceRun(IDLE, {
      type: "load",
      stored: {
        investigation_id: "abc",
        done: false,
        result: null,
        steps: [step("collect")],
        review: REVIEW,
      },
    });
    expect(s.status).toBe("review");
    expect(s.review).toEqual(REVIEW);
  });

  it("loading an unfinished stored run without a review shows its steps and an error", () => {
    const s = reduceRun(IDLE, {
      type: "load",
      stored: {
        investigation_id: "abc",
        done: false,
        result: null,
        steps: [step("collect")],
        review: null,
      },
    });
    expect(s.status).toBe("error");
    expect(s.steps).toHaveLength(1);
  });

  it("a stopped run keeps its steps and is not an error", () => {
    let s = reduceRun(IDLE, { type: "start" });
    s = reduceRun(s, { type: "step", step: step("collect") });
    s = reduceRun(s, { type: "stop" });
    expect(s.status).toBe("stopped");
    expect(s.error).toBeNull();
    expect(s.steps).toHaveLength(1);
  });

  it("shows a loading state while a stored run is fetched", () => {
    const s = reduceRun(IDLE, { type: "loading" });
    expect(s.status).toBe("loading");
  });
});
