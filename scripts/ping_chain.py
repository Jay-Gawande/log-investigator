"""Live check of the failover wiring: sends tiny requests through the same code the app uses
(FailoverOpenAI for the old pipeline, get_structured for the agent) and shows which provider answered.

Run from the project root:
    uv run python -m scripts.ping_chain                      # plain call through the chain
    uv run python -m scripts.ping_chain --structured         # also the structured-output call the agent uses
    uv run python -m scripts.ping_chain --repeat 3

Simulate a dead primary (needs LLM_FALLBACK_* in .env). Shell variables override .env, and port 9 refuses connections:
    LLM_BASE_URL=http://127.0.0.1:9/v1 uv run python -m scripts.ping_chain --structured

Force one provider only:
    LLM_MODE=primary uv run python -m scripts.ping_chain
    LLM_MODE=fallback uv run python -m scripts.ping_chain
"""
import argparse
import time

from app.llm_providers import FailoverOpenAI, get_chain

STRUCTURED_PROMPT = """You are an SRE. Use ONLY this evidence.
Timeline (ordered by first appearance):
- db-service ERROR DB_CONNECTION_FAILED first_seen 14:05:00, 840 occurrences
- order-service ERROR DEPENDENCY_FAILURE first_seen 14:05:03, 840 occurrences
- api-gateway ERROR TIMEOUT first_seen 14:05:03, 840 occurrences
Decide the single root cause (service, error type), the propagation path, and confidence."""


def show(events):
    for e in events:
        mark = "ok  " if e["ok"] else ("FAIL" if e.get("retryable") else "ERR ")
        error = f"  {e['error'][:110]}" if e["error"] else ""
        print(f"      {mark} {e['provider']:<9} {e['model']}{error}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--structured", action="store_true", help="also test the agent's structured-output call")
    args = ap.parse_args()

    chain = get_chain()
    print(f"mode: {chain.mode}   breaker: {chain.breaker_seconds}s")
    for p in chain.providers:
        print(f"  {p.name}: {p.model} @ {p.host}")
    print()

    client = FailoverOpenAI()
    for i in range(args.repeat):
        chain.drain_events()
        t0 = time.perf_counter()
        try:
            r = client.chat.completions.create(
                model="ignored",   # replaced by each provider's own model
                messages=[{"role": "user", "content": "Reply with one word: pong"}],
                max_tokens=500,
            )
            out = repr((r.choices[0].message.content or "").strip()[:40])
        except Exception as ex:  # noqa: BLE001
            out = f"RAISED {type(ex).__name__}: {str(ex)[:120]}"
        print(f"[plain {i + 1}/{args.repeat}] {out}  ({time.perf_counter() - t0:.1f}s)")
        show(chain.drain_events())

    if args.structured:
        from app.agent.llm import get_structured
        from app.agent.schemas import Hypothesis

        print()
        for i in range(args.repeat):
            chain.drain_events()
            t0 = time.perf_counter()
            try:
                h = get_structured(Hypothesis).invoke(STRUCTURED_PROMPT)
                out = f"{h.root_cause_service}/{h.root_cause_error_type} confidence={h.confidence}"
            except Exception as ex:  # noqa: BLE001
                out = f"RAISED {type(ex).__name__}: {str(ex)[:120]}"
            print(f"[structured {i + 1}/{args.repeat}] {out}  ({time.perf_counter() - t0:.1f}s)")
            show(chain.drain_events())

    print("\nstatus:", chain.status())


if __name__ == "__main__":
    main()
