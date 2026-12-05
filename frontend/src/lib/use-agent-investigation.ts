"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";
import { resumeAgentInvestigation, streamAgentInvestigation } from "./api";
import type {
  AgentEvent,
  AgentRequest,
  AgentStep,
  InvestigationResult,
  ReviewDecision,
  ReviewRequest,
  StoredInvestigation,
} from "./types";

export type AgentRun = {
  status:
    | "idle"
    | "loading"
    | "running"
    | "review"
    | "done"
    | "stopped"
    | "error";
  investigationId: string | null;
  steps: AgentStep[];
  result: InvestigationResult | null;
  review: ReviewRequest | null; // set while the run waits for a human decision
  error: unknown;
};

export const IDLE: AgentRun = {
  status: "idle",
  investigationId: null,
  steps: [],
  result: null,
  review: null,
  error: null,
};

export type RunAction =
  | { type: "start" }
  | { type: "resume" }
  | { type: "id"; id: string }
  | { type: "step"; step: AgentStep }
  | { type: "review"; review: ReviewRequest }
  | { type: "result"; result: InvestigationResult }
  | { type: "fail"; error: unknown }
  | { type: "load"; stored: StoredInvestigation }
  | { type: "loading" }
  | { type: "stop" };

export function reduceRun(state: AgentRun, action: RunAction): AgentRun {
  switch (action.type) {
    case "start":
      return { ...IDLE, status: "running" };
    case "resume":
      return { ...state, status: "running", review: null, error: null };
    case "id":
      return { ...state, investigationId: action.id };
    case "step":
      return { ...state, steps: [...state.steps, action.step] };
    case "review":
      return {
        ...state,
        status: "review",
        review: action.review,
        investigationId: action.review.investigation_id,
      };
    case "result":
      return { ...state, status: "done", result: action.result, review: null };
    case "fail":
      return { ...state, status: "error", error: action.error };
    case "loading":
      return { ...IDLE, status: "loading" };
    case "stop":
      return { ...state, status: "stopped" };
    case "load": {
      const { stored } = action;
      const base = {
        investigationId: stored.investigation_id,
        steps: stored.steps,
      };
      if (stored.result)
        return { ...IDLE, ...base, status: "done", result: stored.result };
      if (stored.review)
        return { ...IDLE, ...base, status: "review", review: stored.review };
      return {
        ...IDLE,
        ...base,
        status: "error",
        error: new Error(
          "This investigation did not finish, so there is no result to show.",
        ),
      };
    }
  }
}

type Opener = (
  onEvent: (e: AgentEvent) => void,
  signal: AbortSignal,
) => Promise<void>;

/** Runs the agent over the streaming endpoint and keeps the live steps, the result, a pending review and any error. */
export function useAgentInvestigation() {
  const [run, dispatch] = useReducer(reduceRun, IDLE);
  const controller = useRef<AbortController | null>(null);

  // stop reading the stream when the page is closed
  useEffect(() => () => controller.current?.abort(), []);

  const consume = useCallback(async (open: Opener) => {
    controller.current?.abort();
    const mine = new AbortController();
    controller.current = mine;

    let finished = false;
    const onEvent = (e: AgentEvent) => {
      switch (e.event) {
        case "start":
          dispatch({ type: "id", id: e.data.investigation_id });
          break;
        case "step":
          dispatch({ type: "step", step: e.data });
          break;
        case "review":
          finished = true;
          dispatch({ type: "review", review: e.data });
          break;
        case "result":
          finished = true;
          dispatch({ type: "result", result: e.data });
          break;
        case "error":
          finished = true;
          dispatch({ type: "fail", error: new Error(e.data.message) });
          break;
      }
    };

    try {
      await open(onEvent, mine.signal);
      if (!finished) {
        dispatch({
          type: "fail",
          error: new Error(
            "The connection closed before the investigation finished.",
          ),
        });
      }
    } catch (err) {
      if (!mine.signal.aborted) dispatch({ type: "fail", error: err });
    }
  }, []);

  const start = useCallback(
    (body: AgentRequest) => {
      dispatch({ type: "start" });
      return consume((onEvent, signal) =>
        streamAgentInvestigation(body, onEvent, signal),
      );
    },
    [consume],
  );

  const investigationId = run.investigationId;
  const resume = useCallback(
    (decision: ReviewDecision) => {
      if (!investigationId) {
        dispatch({
          type: "fail",
          error: new Error("There is no investigation to resume."),
        });
        return Promise.resolve();
      }
      dispatch({ type: "resume" });
      return consume((onEvent, signal) =>
        resumeAgentInvestigation(investigationId, decision, onEvent, signal),
      );
    },
    [consume, investigationId],
  );

  const cancel = useCallback(() => {
    controller.current?.abort();
    dispatch({ type: "stop" });
  }, []);

  const load = useCallback(
    (stored: StoredInvestigation) => dispatch({ type: "load", stored }),
    [],
  );
  const beginLoad = useCallback(() => dispatch({ type: "loading" }), []);
  const fail = useCallback(
    (error: unknown) => dispatch({ type: "fail", error }),
    [],
  );

  return { run, start, resume, cancel, load, beginLoad, fail };
}
