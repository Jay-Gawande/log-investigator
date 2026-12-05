import { buildQuery } from "./query-string";
import type {
  InvestigateRequest,
  InvestigationResult,
  LogsPage,
  Meta,
  Overview,
  Trace,
  AgentEvent,
  StoredInvestigation,
  AgentRequest,
  ReviewDecision,
} from "./types";
import { parseSse } from "./sse";

export type FieldErrors = Record<string, string>;

export class ApiError extends Error {
  status: number;
  fieldErrors: FieldErrors;

  constructor(status: number, message: string, fieldErrors: FieldErrors = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

const SKIP_LOC = new Set(["body", "query", "path"]);

/** Turn FastAPI's `detail` (a string, or a list of {loc, msg}) into a message plus per-field errors. */
export function parseDetail(detail: unknown): {
  message: string;
  fields: FieldErrors;
} {
  if (typeof detail === "string") return { message: detail, fields: {} };
  if (Array.isArray(detail)) {
    const fields: FieldErrors = {};
    const messages: string[] = [];
    for (const item of detail) {
      const loc: unknown[] = Array.isArray(item?.loc) ? item.loc : [];
      const raw: string =
        typeof item?.msg === "string" ? item.msg : "Invalid value";
      const msg = raw.replace(/^Value error, /, "");
      const name = loc
        .filter((p) => typeof p === "string" && !SKIP_LOC.has(p))
        .join(".");
      if (name) {
        if (!fields[name]) fields[name] = msg;
        messages.push(`${name}: ${msg}`);
      } else {
        messages.push(msg);
      }
    }
    return { message: messages.join("; ") || "Invalid request", fields };
  }
  return { message: "Request failed", fields: {} };
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, init);
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err; // the caller cancelled
    throw new ApiError(0, "Cannot reach the backend. Is the API running?");
  }
  if (!res.ok) {
    let detail: unknown = null;
    try {
      detail = (await res.json()).detail;
    } catch {
      // body was not JSON
    }
    if (detail == null) {
      const message =
        res.status >= 500
          ? `Server error (${res.status})`
          : `Request failed (${res.status})`;
      throw new ApiError(res.status, message);
    }
    const { message, fields } = parseDetail(detail);
    throw new ApiError(res.status, message, fields);
  }
  return res;
}

async function getJson<T>(path: string): Promise<T> {
  return (await send(path)).json() as Promise<T>;
}

/** The API accepts ISO timestamps; allow a space separator from stored values. */
const iso = (ts: string) => ts.replace(" ", "T");

export type OverviewParams = {
  start: string;
  end: string;
  bucket_minutes?: number;
  service?: string;
};
export type LogsParams = {
  start: string;
  end: string;
  service?: string;
  level?: string;
  error_type?: string;
  request_id?: string;
  q?: string;
  order?: "asc" | "desc";
  limit?: number;
  offset?: number;
};

export const getHealth = () => getJson<{ status: string }>("/health");
export const getMeta = () => getJson<Meta>("/meta");

export const getOverview = (p: OverviewParams) =>
  getJson<Overview>(
    `/logs/overview${buildQuery({ ...p, start: iso(p.start), end: iso(p.end) })}`,
  );

export const getLogs = (p: LogsParams) =>
  getJson<LogsPage>(
    `/logs${buildQuery({ ...p, start: iso(p.start), end: iso(p.end) })}`,
  );

export const getTrace = (id: string) =>
  getJson<Trace>(`/requests/${encodeURIComponent(id)}`);

const postJson = (path: string, body: unknown, signal?: AbortSignal) =>
  send(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });

export const investigate = async (
  body: InvestigateRequest,
): Promise<InvestigationResult> =>
  (await postJson("/investigate", body)).json();

export async function renderReport(
  result: InvestigationResult,
): Promise<string> {
  const res = await send("/report/render", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(result),
  });
  return res.text();
}

export const getInvestigation = (id: string) =>
  getJson<StoredInvestigation>(`/investigations/${encodeURIComponent(id)}`);

async function readEvents(
  res: Response,
  onEvent: (event: AgentEvent) => void,
): Promise<void> {
  if (!res.body)
    throw new ApiError(0, "This browser cannot read streamed responses.");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    let chunk: ReadableStreamReadResult<Uint8Array>;
    try {
      chunk = await reader.read();
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") throw err; // the caller cancelled
      throw new ApiError(
        0,
        "The connection to the server was cut off mid-run. Check the API terminal for the error.",
      );
    }
    if (chunk.done) {
      buffer += decoder.decode();
      if (buffer.trim()) {
        for (const e of parseSse(buffer + "\n\n").events)
          onEvent(e as AgentEvent);
      }
      break;
    }
    buffer += decoder.decode(chunk.value, { stream: true });
    const parsed = parseSse(buffer);
    buffer = parsed.rest;
    for (const e of parsed.events) onEvent(e as AgentEvent);
  }
}

/** Run the agent and receive its steps as they happen (Server-Sent Events over a POST). */
export async function streamAgentInvestigation(
  body: AgentRequest,
  onEvent: (event: AgentEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  await readEvents(
    await postJson("/investigate/agent/stream", body, signal),
    onEvent,
  );
}

/** Continue a run that is waiting for a human decision. */
export async function resumeAgentInvestigation(
  id: string,
  decision: ReviewDecision,
  onEvent: (event: AgentEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  await readEvents(
    await postJson(
      `/investigations/${encodeURIComponent(id)}/resume`,
      decision,
      signal,
    ),
    onEvent,
  );
}
