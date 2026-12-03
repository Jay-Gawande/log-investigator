"""Read-only tools the agent can use.

Tools are built per investigation (make_tools) so each one is bound to the anomalous window.
Safety rules:
  - no model-written SQL: every value goes through bound parameters
  - hard caps on rows, groups, trace events, look-back and message length
  - log text is untrusted data; it is truncated here and fenced in the prompt
"""
from datetime import timedelta

import pandas as pd
from langchain_core.tools import tool

from ..db import query_df
from ..explore.queries import UUID_RE, request_trace
from ..explore.queries import search_logs as _search_logs
from ..investigator.correlate import error_groups as _error_groups
from ..investigator.pipeline import to_jsonable

MAX_LOG_ROWS = 50
MAX_TRACE_EVENTS = 30
MAX_GROUPS = 25
MAX_MESSAGE_CHARS = 200
MIN_LOOKBACK_MIN = 5
MAX_LOOKBACK_MIN = 240


def _trunc(value, n=MAX_MESSAGE_CHARS):
    if value is None:
        return None
    s = str(value)
    return s if len(s) <= n else s[:n] + "..."


def _clamp(value, lo, hi):
    return max(lo, min(hi, int(value)))


def make_tools(start, end) -> dict:
    """Return {tool_name: tool} for the window [start, end)."""
    s = pd.Timestamp(start).to_pydatetime()
    e = pd.Timestamp(end).to_pydatetime()
    window_minutes = max((e - s).total_seconds() / 60, 1.0)

    @tool
    def get_error_groups(service: str = "", top: int = 10) -> list:
        """List the most frequent ERROR/WARN message patterns inside the incident window, optionally for one service. Each group has count, first_seen and last_seen."""
        top = _clamp(top, 1, MAX_GROUPS)
        df = _error_groups(s, e, top=500)
        if df.empty:
            return []
        if service:
            df = df[df["service"] == service]
        rows = df.head(top).to_dict("records")
        for r in rows:
            r["pattern"] = _trunc(r["pattern"])
        return to_jsonable(rows)

    @tool
    def search_logs(service: str = "", level: str = "", error_type: str = "", text: str = "", limit: int = 20) -> dict:
        """Search raw log lines inside the incident window, oldest first. Filter by service, level (INFO, WARN, ERROR), error_type, or text contained in the message. Returns at most 50 lines."""
        limit = _clamp(limit, 1, MAX_LOG_ROWS)
        res = _search_logs(
            s, e,
            service=service or None,
            level=level.upper() if level else None,
            error_type=error_type or None,
            q=text or None,
            order="asc",
            limit=limit,
        )
        lines = [{**item, "message": _trunc(item["message"])} for item in res["items"]]
        return {"lines": lines, "has_more": res["has_more"]}

    @tool
    def trace_request(request_id: str) -> dict:
        """Show every log line of ONE request across all services in time order. Use a request_id taken from search_logs or from the evidence."""
        rid = (request_id or "").strip()
        if not UUID_RE.match(rid):
            raise ValueError("request_id must be a UUID")
        trace = request_trace(rid)
        if trace is None:
            raise ValueError("no log lines for this request_id")
        events = [
            {k: (_trunc(v) if k == "message" else v) for k, v in ev.items() if k != "id"}
            for ev in trace["events"][:MAX_TRACE_EVENTS]
        ]
        return {
            "request_id": rid,
            "duration_ms": trace["duration_ms"],
            "services": trace["services"],
            "events": events,
        }

    @tool
    def compare_windows(minutes_before: int = 30) -> list:
        """Compare ERROR/WARN counts per (service, level, error_type) inside the incident window with the N minutes before it. A group with many lines before the window already existed (background noise); a group with none before it is new. Also gives the earliest occurrence."""
        mb = _clamp(minutes_before, MIN_LOOKBACK_MIN, MAX_LOOKBACK_MIN)
        b = s - timedelta(minutes=mb)
        df = query_df("""
            SELECT service, level, COALESCE(error_type, '-') AS error_type,
                   CAST(SUM(ts >= :s) AS SIGNED) AS in_window,
                   CAST(SUM(ts < :s) AS SIGNED) AS before_window,
                   MIN(ts) AS first_seen
            FROM logs
            WHERE level IN ('ERROR', 'WARN') AND ts >= :b AND ts < :e
            GROUP BY service, level, error_type
            ORDER BY in_window DESC
            LIMIT :n
        """, s=s, b=b, e=e, n=MAX_GROUPS)
        rows = []
        for r in df.to_dict("records"):
            in_w, before_w = int(r["in_window"]), int(r["before_window"])
            rows.append({
                "service": r["service"],
                "level": r["level"],
                "error_type": r["error_type"],
                "in_window": in_w,
                "before_window": before_w,
                "per_min_in_window": round(in_w / window_minutes, 2),
                "per_min_before": round(before_w / mb, 3),
                "first_seen": str(r["first_seen"]),
            })
        return rows

    @tool
    def latency_by_service(minutes_before: int = 30) -> list:
        """Average and maximum latency_ms per service inside the incident window versus the N minutes before it. Use it to spot slowdowns that produce few or no errors."""
        mb = _clamp(minutes_before, MIN_LOOKBACK_MIN, MAX_LOOKBACK_MIN)
        b = s - timedelta(minutes=mb)
        df = query_df("""
            SELECT service,
                   CAST(ROUND(AVG(CASE WHEN ts >= :s THEN latency_ms END)) AS SIGNED) AS avg_ms_in_window,
                   MAX(CASE WHEN ts >= :s THEN latency_ms END) AS max_ms_in_window,
                   CAST(ROUND(AVG(CASE WHEN ts < :s THEN latency_ms END)) AS SIGNED) AS avg_ms_before,
                   MAX(CASE WHEN ts < :s THEN latency_ms END) AS max_ms_before
            FROM logs
            WHERE ts >= :b AND ts < :e AND latency_ms IS NOT NULL
            GROUP BY service
            ORDER BY service
        """, s=s, b=b, e=e)
        return to_jsonable(df.to_dict("records"))

    tools = [get_error_groups, search_logs, trace_request, compare_windows, latency_by_service]
    return {t.name: t for t in tools}


def build_args(action: dict) -> dict:
    """Turn the flat NextAction fields into the arguments of the chosen tool. Unused ("" / 0) are dropped."""
    name = action["action"]
    if name == "get_error_groups":
        args = {"service": action.get("service"), "top": action.get("limit")}
    elif name == "search_logs":
        args = {k: action.get(k) for k in ("service", "level", "error_type", "text", "limit")}
    elif name == "trace_request":
        args = {"request_id": action.get("request_id")}
    elif name in ("compare_windows", "latency_by_service"):
        args = {"minutes_before": action.get("minutes_before")}
    else:
        raise ValueError(f"unknown tool: {name}")
    return {k: v for k, v in args.items() if v not in (None, "", 0)}


def tool_catalog(tools: dict) -> str:
    """Prompt text listing the tools, generated from the tool objects themselves."""
    lines = []
    for t in tools.values():
        params = ", ".join(t.args.keys())
        lines.append(f"- {t.name}({params}): {' '.join(t.description.split())}")
    lines.append("- finish: stop investigating once you have enough evidence to name the root cause.")
    return "\n".join(lines)
