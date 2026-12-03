"""Run the LangGraph agent on all three incident kinds and save results (mirror of scripts/baseline.py).

For each kind it:
  1. empties the logs table            <-- WARNING: deletes all rows in `logs`
  2. generates synthetic data with the incident at 14:05-14:17 on 2026-10-01
  3. calls investigate_agent() in-process (no API server needed)
  4. saves the full result to output/agent_<kind>.json and prints a summary with the agent steps

Needs: MariaDB running with the `logs` table, and a working .env (DB_URL + LLM_*).

Run from the project root:
    uv run python -m scripts.agent_run
    uv run python -m scripts.agent_run --n 10000
    uv run python -m scripts.agent_run --kinds db_failure high_latency
"""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from app.agent.runner import investigate_agent
from app.db import engine
from app.generator import generate

ALL_KINDS = ["db_failure", "auth_failure", "high_latency"]
DAY = datetime(2026, 10, 1, 0, 0, 0)
END = datetime(2026, 10, 1, 23, 59, 59)
DESCRIPTION = "Users reported failures around 2 PM"
OUT_DIR = Path("output")


def describe_step(s):
    node = s["node"]
    if node == "plan":
        extra = s.get("note") or f"{s.get('action')}: {s.get('thought', '')}"
        if s.get("error"):
            extra = f"ERROR {s['error']}"
        return f"plan      {extra}" + (f"  ({s['llm_ms']} ms)" if s.get("llm_ms") is not None else "")
    if node == "run_tool":
        err = f"  ERROR {s['error']}" if s.get("error") else ""
        return f"run_tool  {s.get('tool')} {json.dumps(s.get('args'))}{err}  ({s.get('tool_ms')} ms)"
    if node == "propose":
        if s.get("error"):
            return f"propose   ERROR {s['error']}"
        return (f"propose   {s.get('service')}/{s.get('error_type')} "
                f"confidence={s.get('confidence')}  ({s.get('llm_ms')} ms)")
    if node == "verify":
        return f"verify    attempt {s.get('attempt')} verified={s.get('verified')}"
    return f"{node:<9} {s.get('note', '')}"


def summarize(kind, result, seconds):
    print(f"\n--- {kind} ({seconds:.1f}s) ---")
    status = result.get("status")
    print(f"status: {status}")
    if status != "ok":
        return
    h, v = result["hypothesis"], result["verification"]
    ag = result["agent"]
    print(f"root cause: {h.get('root_cause_service')} / {h.get('root_cause_error_type')}")
    print(f"source: {h.get('source')}   confidence: {h.get('confidence')}")
    print(f"verified: {v.get('verified')}   coverage: {v.get('coverage_of_failing_requests')}")
    print(f"attempts: {len(result['attempts'])}   tool_calls: {ag['tool_calls']}   llm_calls: {ag['llm_calls']}")
    print("steps:")
    for s in ag["steps"]:
        print("  " + describe_step(s))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20000, help="requests to generate per kind")
    ap.add_argument("--kinds", nargs="+", choices=ALL_KINDS, default=ALL_KINDS)
    args = ap.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    timings = {}

    for kind in args.kinds:
        print(f"\n=== {kind}: truncating and generating {args.n} requests ===")
        with engine.begin() as c:
            c.execute(text("TRUNCATE TABLE logs"))
        t0 = time.time()
        generate(args.n, DAY, kind, inc_start_min=14 * 60 + 5, inc_len_min=12)
        print(f"generated in {time.time() - t0:.1f}s")

        t0 = time.time()
        try:
            result = investigate_agent(DESCRIPTION, DAY, END)
        except Exception as ex:  # noqa: BLE001
            print(f"investigate_agent() raised {type(ex).__name__}: {ex}")
            result = {"status": "exception", "error": f"{type(ex).__name__}: {ex}"}
        seconds = time.time() - t0
        timings[kind] = seconds

        path = OUT_DIR / f"agent_{kind}.json"
        path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        print(f"saved {path}")
        summarize(kind, result, seconds)

    print("\n=== done ===")
    print({k: round(v, 1) for k, v in timings.items()})


if __name__ == "__main__":
    main()
