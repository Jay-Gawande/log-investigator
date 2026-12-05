"""Graph nodes and routers. Each node takes the state and returns only the keys it changes."""
import json
import time
from datetime import datetime
import pandas as pd

from ..config import AGENT_MAX_ATTEMPTS, AGENT_MAX_TOOL_CALLS
from ..investigator.evidence import collect_evidence
from ..investigator.hypothesis import rule_based_hypothesis
from ..investigator.pipeline import to_jsonable
from ..investigator.verify import verify
from .llm import get_structured
from .prompts import build_plan_prompt, build_propose_prompt
from .schemas import Hypothesis, NextAction
from .state import AgentState
from .tools import build_args, make_tools

PREVIEW_CHARS = 400


def _preview(observation, limit=PREVIEW_CHARS):
    """Short text summary of a tool result, shown in the trace."""
    body = {"error": observation["error"]} if observation.get("error") else observation.get("output")
    text = json.dumps(body, default=str, separators=(",", ":"))
    return text if len(text) <= limit else text[:limit] + "..."

def _step(node, **info):
    return {"node": node, "at": datetime.now().isoformat(timespec="milliseconds"), **info}


def _ms(t0):
    return round((time.perf_counter() - t0) * 1000)


def _llm_failure(state, node, ex):
    msg = f"{type(ex).__name__}: {ex}"
    return {
        "llm_failed": True,
        "attempts_log": [{"attempt": state.get("attempt", 1), "error": msg}],
        "steps": [_step(node, error=msg)],
    }


def _call_key(tool_name, args):
    return (tool_name, json.dumps(args, sort_keys=True, default=str))


# ------------------------------------------------------------------ nodes

def collect(state: AgentState) -> dict:
    """Deterministic baseline: anomaly window + services, error groups, traces, timeline."""
    description, start, end = state["description"], state["start"], state["end"]
    evidence = collect_evidence(start, end)
    if evidence is None:
        result = {
            "status": "no_anomaly_found",
            "incident": description,
            "requested_range": {"start": str(start), "end": str(end)},
        }
        return {"result": to_jsonable(result), "steps": [_step("collect", note="no anomaly found")]}

    evidence = to_jsonable(evidence)
    p = evidence["period"]
    return {
        "evidence": evidence,
        "period": p,
        "attempt": 1,
        "tool_calls_used": 0,
        "steps": [_step("collect", note=f"anomalous period {p['start']} -> {p['end']}",
                        services=[s["service"] for s in evidence["services"]])],
    }


def plan(state: AgentState) -> dict:
    """The LLM picks the next tool (or 'finish')."""
    if state["tool_calls_used"] >= AGENT_MAX_TOOL_CALLS:
        return {
            "next_action": {"action": "finish", "thought": "tool budget reached"},
            "steps": [_step("plan", action="finish", note="tool budget reached")],
        }

    tools = make_tools(state["period"]["start"], state["period"]["end"])
    prompt = build_plan_prompt(state, tools, AGENT_MAX_TOOL_CALLS - state["tool_calls_used"])
    t0 = time.perf_counter()
    try:
        action = get_structured(NextAction).invoke(prompt).model_dump()
    except Exception as ex:  # quota, network, bad structured reply...
        return _llm_failure(state, "plan", ex)
    return {
        "next_action": action,
        "steps": [_step("plan", action=action["action"], thought=action["thought"],
                llm_ms=_ms(t0), prompt_chars=len(prompt))],
    }


def run_tool(state: AgentState) -> dict:
    """Execute the chosen tool. Errors become observations, never exceptions."""
    action = state["next_action"]
    name = action["action"]
    args = build_args(action)
    seen = {_call_key(o["tool"], o["args"]) for o in state.get("observations", [])}

    t0 = time.perf_counter()
    output, error = None, None
    if _call_key(name, args) in seen:
        error = "duplicate call skipped; use the earlier observation"
    else:
        try:
            tools = make_tools(state["period"]["start"], state["period"]["end"])
            output = tools[name].invoke(args)
        except Exception as ex:  # bad arguments, unknown request id, DB error...
            error = f"{type(ex).__name__}: {ex}"

    observation = to_jsonable({
        "attempt": state["attempt"], "tool": name, "args": args, "output": output, "error": error,
    })
    return {
        "observations": [observation],
        "tool_calls_used": state["tool_calls_used"] + 1,
        "steps": [_step("run_tool", tool=name, args=args, error=error, tool_ms=_ms(t0),
                        preview=_preview(observation))],
    }


def propose(state: AgentState) -> dict:
    """One structured-output call: the final hypothesis."""
    prompt = build_propose_prompt(state)
    t0 = time.perf_counter()
    try:
        hyp = get_structured(Hypothesis).invoke(prompt).model_dump()
    except Exception as ex:
        return _llm_failure(state, "propose", ex)
    return {
        "hypothesis": hyp,
        "steps": [_step("propose", service=hyp["root_cause_service"],
                        error_type=hyp["root_cause_error_type"],
                        confidence=hyp["confidence"], llm_ms=_ms(t0),
                        prompt_chars=len(prompt), hypothesis=hyp)],
    }


def verify_hypothesis(state: AgentState) -> dict:
    """The existing deterministic verifier checks the claim against the logs."""
    p = state["period"]
    ver = verify(state["hypothesis"], p["start"], p["end"])
    entry = {"attempt": state["attempt"], "hypothesis": state["hypothesis"], "verification": ver}
    return {
        "verification": ver,
        "attempts_log": [entry],
        "steps": [_step("verify", verified=bool(ver.get("verified")), attempt=state["attempt"],
                        verification=ver)],
    }


def revise(state: AgentState) -> dict:
    """Start another attempt: counters reset, the rejected hypothesis is shown to the LLM via attempts_log."""
    return {
        "attempt": state["attempt"] + 1,
        "tool_calls_used": 0,
        "steps": [_step("revise", note=f"starting attempt {state['attempt'] + 1}")],
    }


def fallback(state: AgentState) -> dict:
    """Rule-based hypothesis, used when the LLM keeps failing verification or errors out."""
    p = state["period"]
    # The evidence is JSON-safe: timestamps are strings, some with milliseconds and some without.
    # rule_based_hypothesis() expects real timestamps, so parse each one on its own.
    evidence = dict(state["evidence"])
    evidence["timeline"] = [
        {**row, "first_seen": pd.Timestamp(row["first_seen"])} for row in evidence["timeline"]
    ]
    hyp = rule_based_hypothesis(evidence)
    ver = verify(hyp, p["start"], p["end"])
    entry = {"attempt": "fallback", "hypothesis": hyp, "verification": ver}
    return {
        "hypothesis": hyp,
        "verification": ver,
        "attempts_log": [entry],
        "steps": [_step("fallback", verified=bool(ver.get("verified")), hypothesis=hyp, verification=ver)],
    }


def finalize(state: AgentState) -> dict:
    """Assemble the same result shape as investigator.pipeline.investigate()."""
    hyp = dict(state["hypothesis"])
    hyp.setdefault("source", "llm")
    result = {
        "status": "ok",
        "incident": state["description"],
        "requested_range": {"start": str(state["start"]), "end": str(state["end"])},
        **state["evidence"],  # period, services, error_groups, traces, timeline
        "hypothesis": hyp,
        "verification": state["verification"],
        "attempts": state["attempts_log"],
    }
    return {"result": to_jsonable(result)}


# ------------------------------------------------------------------ routers

def route_after_collect(state: AgentState) -> str:
    return "end" if state.get("result") else "plan"


def route_after_plan(state: AgentState) -> str:
    if state.get("llm_failed"):
        return "fallback"
    if state["next_action"]["action"] == "finish":
        return "propose"
    return "run_tool"


def route_after_propose(state: AgentState) -> str:
    return "fallback" if state.get("llm_failed") else "verify"


def route_after_verify(state: AgentState) -> str:
    if state["verification"].get("verified"):
        return "finalize"
    if state["attempt"] < AGENT_MAX_ATTEMPTS:
        return "revise"
    return "fallback"
