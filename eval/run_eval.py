"""Evaluate the baseline pipeline against the LangGraph agent on seeded synthetic incidents.

For every (scenario, seed): empty the logs table, generate the data once, then run each system
`reps` times (LLM output varies between runs). Results are written to a CSV after every run,
so an interrupted evaluation keeps what it has, and a Markdown summary is written at the end.

WARNING: deletes all rows in the `logs` table.

Run from the project root:
    uv run python -m eval.run_eval                       # 6 scenarios x 3 seeds x 2 reps x 2 systems = 72 runs
    uv run python -m eval.run_eval --seeds 1 --reps 1    # quick check (12 runs)
    uv run python -m eval.run_eval --scenarios red_herring two_incidents --systems agent
"""
import argparse
import csv
import random
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
from faker import Faker
from sqlalchemy import text

from app.agent.runner import investigate_agent
from app.db import engine
from app.investigator.pipeline import investigate
from app.llm_providers import get_chain

from .scenario_data import generate_scenario
from .scenarios import RANGE_END, RANGE_START, SCENARIOS

SYSTEMS = {"baseline": investigate, "agent": investigate_agent}

COLUMNS = [
    "scenario", "seed", "rep", "system", "status", "correct", "window_ok", "verified", "source",
    "fallback_reason", "service", "error_type", "confidence", "attempts", "tool_calls", "llm_calls", "llm_errors",
    "models_used", "failovers", "seconds", "error",
]

# ------------------------------------------------------------------ one run

def run_system(system, scenario):
    fn = SYSTEMS[system]
    chain = get_chain()
    chain.drain_events()                      # forget events of earlier runs
    t0 = time.perf_counter()
    try:
        result, err = fn(scenario.description, *scenario.search()), ""
    except Exception as ex:  # noqa: BLE001 - record any failure and keep evaluating
        result, err = {"status": "exception"}, f"{type(ex).__name__}: {ex}"
    seconds = time.perf_counter() - t0
    return result, err, seconds, chain.drain_events()

def right_window(result, scenario):
    period = result.get("period")
    if not period:
        return False
    start, end = pd.Timestamp(period["start"]), pd.Timestamp(period["end"])
    exp_start, exp_end = scenario.window()
    return bool(start < exp_end and end > exp_start)


def to_row(scenario, seed, rep, system, result, err, seconds, events):
    hyp = result.get("hypothesis") or {}
    ver = result.get("verification") or {}
    attempts = result.get("attempts") or []
    ok = result.get("status") == "ok"
    service, error_type = hyp.get("root_cause_service"), hyp.get("root_cause_error_type")
    llm_errors = [a["error"] for a in attempts if "error" in a]

    if system == "agent":
        agent = result.get("agent") or {}
        tool_calls, llm_calls = agent.get("tool_calls", 0), agent.get("llm_calls", 0)
    else:
        tool_calls = 0
        llm_calls = sum(1 for a in attempts if a.get("attempt") != "fallback")

    return {
        "scenario": scenario.name, "seed": seed, "rep": rep, "system": system,
        "status": result.get("status"),
        "correct": ok and (service, error_type) == scenario.truth,
        "window_ok": ok and right_window(result, scenario),
        "verified": bool(ver.get("verified")) if ok else False,
        "source": hyp.get("source"),
        "fallback_reason": result.get("fallback_reason") or "",
        "service": service, "error_type": error_type, "confidence": hyp.get("confidence"),
        "attempts": sum(1 for a in attempts if a.get("attempt") != "fallback"),
        "tool_calls": tool_calls, "llm_calls": llm_calls, "llm_errors": len(llm_errors),
        "models_used": "+".join(sorted({e["model"] for e in events if e["ok"]})),
        "failovers": sum(1 for e in events if not e["ok"] and e["retryable"]),
        "seconds": round(seconds, 2),
        "error": err or (llm_errors[0][:200] if llm_errors else ""),
    }

# ------------------------------------------------------------------ summary

def _table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def _stats(g):
    pct = lambda s: round(100 * s.mean(), 1)  # noqa: E731
    return [
        len(g), pct(g["correct"]), pct(g["verified"]), pct(g["source"] == "rule_based_fallback"),
        pct(g["window_ok"]), round(g["tool_calls"].mean(), 2), round(g["llm_calls"].mean(), 2),
        round(g["seconds"].mean(), 1),
    ]


def build_summary(rows, scenario_names, systems):
    df = pd.DataFrame(rows)
    header = ["scenario", "system", "runs", "correct %", "verified %", "fallback %",
              "right window %", "avg tool calls", "avg LLM calls", "avg seconds"]
    lines = ["# Evaluation summary", "", f"Runs: {len(df)}   Date: {datetime.now():%Y-%m-%d %H:%M}", "",
             "correct = (service, error_type) equals the ground truth; verified = passed verify(); "
             "fallback = answer came from the rule-based fallback; right window = investigated the incident the user asked about.", ""]
    models = df["models_used"].fillna("").value_counts()
    
    lines += ["## Models used", ""] + _table(
        ["models_used", "runs"], [[m or "(none)", n] for m, n in models.items()]) + [""]
    
    failed_over = int((df["failovers"] > 0).sum())
    if failed_over:
        lines += [f"WARNING: {failed_over} run(s) hit a provider error and failed over, so results may mix models. "
                  "Re-run with LLM_MODE=primary to pin one model.", ""]
    
    per_scenario = []
    for name in scenario_names:
        for system in systems:
            g = df[(df.scenario == name) & (df.system == system)]
            if len(g):
                per_scenario.append([name, system] + _stats(g))
    lines += ["## Per scenario", ""] + _table(header, per_scenario) + [""]

    overall = []
    for system in systems:
        g = df[df.system == system]
        if len(g):
            overall.append(["ALL", system] + _stats(g))
    lines += ["## Overall", ""] + _table(header, overall) + [""]

    fb = df[df["source"] == "rule_based_fallback"]
    lines += ["## Fallbacks by reason", ""]
    if fb.empty:
        lines += ["None.", ""]
    else:
        counts = fb.groupby(["system", "fallback_reason"], dropna=False).size().reset_index(name="runs")
        lines += _table(["system", "reason", "runs"],
                        [[r.system, r.fallback_reason or "(baseline: no reason recorded)", r.runs]
                         for r in counts.itertuples()]) + [""]

    failures = df[~df.correct]
    lines += ["## Incorrect runs", ""]
    if failures.empty:
        lines.append("None.")
    else:
        expected = {n: SCENARIOS[n].truth for n in scenario_names}
        lines += _table(
            ["scenario", "seed", "rep", "system", "got", "expected", "verified", "source", "error"],
            [[r.scenario, r.seed, r.rep, r.system, f"{r.service}/{r.error_type}",
              "/".join(expected[r.scenario]), r.verified, r.source, r.error]
             for r in failures.itertuples()],
        )
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenarios", nargs="+", choices=list(SCENARIOS), default=list(SCENARIOS))
    ap.add_argument("--systems", nargs="+", choices=list(SYSTEMS), default=list(SYSTEMS))
    ap.add_argument("--seeds", type=int, default=3, help="number of seeds per scenario (1..N)")
    ap.add_argument("--reps", type=int, default=2, help="runs per system per generated dataset")
    ap.add_argument("--n", type=int, default=20000, help="requests per generated day")
    ap.add_argument("--pause", type=float, default=0.0, help="seconds to wait between runs")
    ap.add_argument("--out", default="eval/results")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = out_dir / f"run_{stamp}.csv"
    summary_path = out_dir / f"summary_{stamp}.md"

    total = len(args.scenarios) * args.seeds * args.reps * len(args.systems)
    print(f"{total} runs: {len(args.scenarios)} scenarios x {args.seeds} seeds x "
          f"{args.reps} reps x {len(args.systems)} systems")
    print(f"results -> {csv_path}\n")

    rows, done = [], 0
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()

        for name in args.scenarios:
            scenario = SCENARIOS[name]
            for seed in range(1, args.seeds + 1):
                random.seed(seed)
                Faker.seed(seed)
                with engine.begin() as c:
                    c.execute(text("TRUNCATE TABLE logs"))
                t0 = time.time()
                generate_scenario(args.n, RANGE_START, scenario.incidents, noise_p=scenario.noise_p)
                print(f"== {name} seed={seed}: generated in {time.time() - t0:.1f}s")

                for rep in range(1, args.reps + 1):
                    for system in args.systems:
                        result, err, seconds, events = run_system(system, scenario)
                        row = to_row(scenario, seed, rep, system, result, err, seconds, events)
                        rows.append(row)
                        writer.writerow(row)
                        fh.flush()
                        done += 1
                        print(f"[{done}/{total}] {name} seed={seed} rep={rep} {system:<8} -> "
                              f"{row['service']}/{row['error_type']} correct={row['correct']} "
                              f"verified={row['verified']} source={row['source']} "
                              f"tools={row['tool_calls']} {row['seconds']}s"
                              + (f"  ERROR {row['error']}" if row["error"] else ""))
                        if args.pause:
                            time.sleep(args.pause)

    summary = build_summary(rows, args.scenarios, args.systems)
    summary_path.write_text(summary, encoding="utf-8")
    print("\n" + summary)
    print(f"saved {csv_path}\nsaved {summary_path}")


if __name__ == "__main__":
    main()
