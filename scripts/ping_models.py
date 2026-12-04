"""Send a tiny "hi" to one or more models and report which ones work and which return errors
such as "model is experiencing high demand" (HTTP 503 / 429).

Uses LLM_BASE_URL and LLM_API_KEY from .env. Models come from the command line;
with none given it tests LLM_MODEL from .env. Retries are disabled so errors show up immediately.

Run from the project root:
    uv run python -m scripts.ping_models
    uv run python -m scripts.ping_models gemini-2.5-flash gemini-3.5-flash-lite gemini-2.5-flash-lite
    uv run python -m scripts.ping_models gemini-2.5-flash --repeat 5     # check how flaky one model is
"""
import argparse
import os
import time

from dotenv import load_dotenv
from openai import APIConnectionError, APIStatusError, OpenAI

load_dotenv()


def ping(client, model):
    t0 = time.perf_counter()
    try:
        r = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=500,   # room for hidden thinking tokens on reasoning models
        )
        seconds = time.perf_counter() - t0
        choice = r.choices[0]
        reply = (choice.message.content or "").strip().replace("\n", " ")
        note = "" if reply else f" (empty reply, finish_reason={choice.finish_reason})"
        return "OK", seconds, f"{reply[:60]!r}{note}"
    except APIStatusError as ex:
        seconds = time.perf_counter() - t0
        msg = str(ex).replace("\n", " ")
        busy = ex.status_code in (429, 503) or "high demand" in msg.lower() or "overloaded" in msg.lower()
        return ("BUSY" if busy else f"ERR {ex.status_code}"), seconds, msg[:160]
    except APIConnectionError as ex:
        return "ERR conn", time.perf_counter() - t0, str(ex)[:160]
    except Exception as ex:  # noqa: BLE001
        return "ERR", time.perf_counter() - t0, f"{type(ex).__name__}: {str(ex)[:140]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="*", help="model names; default is LLM_MODEL from .env")
    ap.add_argument("--repeat", type=int, default=1, help="pings per model")
    args = ap.parse_args()

    models = args.models or [os.environ.get("LLM_MODEL")]
    if not models[0] or not os.environ.get("LLM_API_KEY"):
        print("Set LLM_API_KEY and LLM_MODEL in .env, or pass model names on the command line.")
        return

    client = OpenAI(
        base_url=os.environ.get("LLM_BASE_URL"),
        api_key=os.environ["LLM_API_KEY"],
        max_retries=0,
        timeout=30,
    )
    print(f"base_url: {os.environ.get('LLM_BASE_URL')}\n")

    summary = {}
    for model in models:
        print(f"--- {model}")
        counts = {}
        for i in range(args.repeat):
            status, seconds, detail = ping(client, model)
            counts[status] = counts.get(status, 0) + 1
            print(f"  [{i + 1}/{args.repeat}] {status:<8} {seconds:5.1f}s  {detail}")
        summary[model] = counts

    print("\n=== summary ===")
    for model, counts in summary.items():
        print(f"{model:<40} " + ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
