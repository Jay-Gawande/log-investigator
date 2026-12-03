"""Phase 0 baseline: run the EXISTING pipeline on all three incident kinds and save results.

For each kind (db_failure, auth_failure, high_latency) it:
  1. empties the logs table            <-- WARNING: deletes all rows in `logs`
  2. generates synthetic data with the incident at 14:05-14:17 on 2026-10-01
  3. calls investigate() in-process (no API server needed)
  4. saves the full result to output/baseline_<kind>.json and prints a summary

Needs: MariaDB running with the `logs` table created, and a working .env (DB_URL + LLM_*).
Makes one to three real LLM calls per kind.

Run from the project root:
    uv run python -m scripts.baseline
    uv run python -m scripts.baseline --n 10000      # fewer requests = faster
"""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from app.db import engine
from app.generator import generate
from app.investigator.pipeline import investigate

KINDS = ["db_failure", "auth_failure", "high_latency"]
DAY = datetime(2026, 10, 1, 0, 0, 0)
END = datetime(2026, 10, 1, 23, 59, 59)
DESCRIPTION = "Users reported failures around 2 PM"
OUT_DIR = Path("output")


def summarize(kind, result, seconds):
    print(f"\n--- {kind} ({seconds:.1f}s) ---")
    status = result.get("status")
    print(f"status: {status}")
    if status != "ok":
        return
    h = result.get("hypothesis", {})
    v = result.get("verification", {})
    p = result.get("period", {})
    print(f"period: {p.get('start')} -> {p.get('end')}")
    print(f"root cause: {h.get('root_cause_service')} / {h.get('root_cause_error_type')}")
    print(f"source: {h.get('source')}   confidence: {h.get('confidence')}")
    print(f"verified: {v.get('verified')}   coverage: {v.get('coverage_of_failing_requests')}")
    attempts = result.get("attempts", [])
    print(f"attempts: {len(attempts)}")
    for a in attempts:
        if "error" in a:
            print(f"  attempt {a['attempt']}: ERROR {a['error']}")
        else:
            ah = a.get("hypothesis", {})
            av = a.get("verification", {})
            print(f"  attempt {a['attempt']}: {ah.get('root_cause_service')}/"
                  f"{ah.get('root_cause_error_type')} verified={av.get('verified')}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20000, help="requests to generate per kind")
    args = ap.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    timings = {}

    for kind in KINDS:
        print(f"\n=== {kind}: truncating and generating {args.n} requests ===")
        with engine.begin() as c:
            c.execute(text("TRUNCATE TABLE logs"))
        t0 = time.time()
        generate(args.n, DAY, kind, inc_start_min=14 * 60 + 5, inc_len_min=12)
        print(f"generated in {time.time() - t0:.1f}s")

        t0 = time.time()
        try:
            result = investigate(DESCRIPTION, DAY, END)
        except Exception as ex:  # noqa: BLE001
            print(f"investigate() raised {type(ex).__name__}: {ex}")
            result = {"status": "exception", "error": f"{type(ex).__name__}: {ex}"}
        seconds = time.time() - t0
        timings[kind] = seconds

        path = OUT_DIR / f"baseline_{kind}.json"
        path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        print(f"saved {path}")
        summarize(kind, result, seconds)

    print("\n=== done ===")
    print({k: round(v, 1) for k, v in timings.items()})
    print("Note: the logs table now holds the last kind's data (high_latency).")


if __name__ == "__main__":
    main()
