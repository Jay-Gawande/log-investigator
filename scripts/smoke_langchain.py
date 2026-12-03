"""Phase 0 smoke test: does your LLM endpoint work with LangChain the way the agent needs?

Checks, in order:
  1. plain invoke
  2. tool calling (the model asks for a tool)
  3. tool round trip (tool result sent back, model answers)
  4. structured output into a Pydantic model (function_calling, json_schema, json_mode)

Uses the same env vars as the app: LLM_BASE_URL, LLM_API_KEY, LLM_MODEL (from .env).
Does not touch the database.

Run from the project root:
    uv run python -m scripts.smoke_langchain
"""
import importlib.metadata as md
import os
import sys
import time

from dotenv import load_dotenv

load_dotenv()

from langchain_core.messages import HumanMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from langchain_openai import ChatOpenAI  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402


# ---------- helpers ----------

RESULTS: list[tuple[str, bool, str]] = []


def run_check(name, fn):
    t0 = time.time()
    try:
        detail = fn()
        ok = True
    except Exception as ex:  # noqa: BLE001 - we want to report any failure
        detail = f"{type(ex).__name__}: {str(ex)[:400]}"
        ok = False
    dt = time.time() - t0
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}  ({dt:.1f}s)")
    print(f"       {detail}\n")


def text_of(msg):
    c = msg.content
    if isinstance(c, str):
        return c
    return str(c)


def usage_of(msg):
    u = getattr(msg, "usage_metadata", None)
    return f" usage={u}" if u else " usage=n/a"


# ---------- fixtures ----------

@tool
def count_errors(service: str, minutes: int = 10) -> str:
    """Return the number of ERROR log lines for a service in the last N minutes."""
    return f"{service} had 412 ERROR lines in the last {minutes} minutes."


class Hypothesis(BaseModel):
    root_cause_service: str = Field(description="service name exactly as in the evidence")
    root_cause_error_type: str = Field(description="error type exactly as in the evidence")
    explanation: str = Field(description="2-4 sentences using numbers from the evidence")
    propagation_path: list[str] = Field(description="services in the order the failure spread")
    confidence: float = Field(ge=0, le=1)


EVIDENCE_PROMPT = """You are an SRE investigating an incident. Use ONLY this evidence.
Timeline (ordered by first appearance):
- db-service ERROR DB_CONNECTION_FAILED first_seen 14:05:00, 840 occurrences
- order-service ERROR DEPENDENCY_FAILURE first_seen 14:05:03, 840 occurrences
- api-gateway ERROR TIMEOUT first_seen 14:05:03, 840 occurrences
Decide the single root cause (service, error type), the propagation path, and confidence.
If you reply in JSON, use the keys root_cause_service, root_cause_error_type, explanation,
propagation_path, confidence."""


# ---------- main ----------

def main():
    api_key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL")
    base_url = os.environ.get("LLM_BASE_URL")
    if not api_key or not model:
        print("LLM_API_KEY and LLM_MODEL must be set in .env")
        sys.exit(2)

    print("=== versions ===")
    for pkg in ("langchain-core", "langchain-openai", "langgraph", "openai", "pydantic"):
        try:
            print(f"{pkg}: {md.version(pkg)}")
        except md.PackageNotFoundError:
            print(f"{pkg}: NOT INSTALLED")
    print(f"python: {sys.version.split()[0]}")
    print(f"model: {model}")
    print(f"base_url: {base_url}\n")

    llm = ChatOpenAI(
        model=model,
        api_key=api_key,
        base_url=base_url,
        max_tokens=2000,  # generous: some models count hidden thinking tokens against this
        timeout=60,
        max_retries=1,
    )

    # 1. plain invoke
    def plain():
        r = llm.invoke("Reply with exactly one word: pong")
        return f"reply={text_of(r)!r}{usage_of(r)}"

    run_check("1. plain invoke", plain)

    # 2. tool calling
    tools_llm = llm.bind_tools([count_errors])

    def tool_call():
        r = tools_llm.invoke(
            [HumanMessage("How many errors did db-service have in the last 15 minutes? Use the tool.")]
        )
        if not r.tool_calls:
            raise RuntimeError(f"model did not request a tool; content={text_of(r)[:200]!r}")
        tc = r.tool_calls[0]
        return f"tool_calls={r.tool_calls}{usage_of(r)}"

    run_check("2. tool calling", tool_call)

    # 3. tool round trip
    def round_trip():
        messages = [HumanMessage("How many errors did db-service have in the last 15 minutes? Use the tool.")]
        ai = tools_llm.invoke(messages)
        if not ai.tool_calls:
            raise RuntimeError("model did not request a tool")
        messages.append(ai)
        for tc in ai.tool_calls:
            messages.append(count_errors.invoke(tc))  # returns a ToolMessage
        final = tools_llm.invoke(messages)
        out = text_of(final).strip()
        if not out:
            raise RuntimeError("empty final answer after tool result")
        return f"final={out[:200]!r}{usage_of(final)}"

    run_check("3. tool round trip", round_trip)

    # 4. structured output, three methods
    structured_ok = []
    for method in ("function_calling", "json_schema", "json_mode"):
        def structured(method=method):
            s_llm = llm.with_structured_output(Hypothesis, method=method)
            r = s_llm.invoke(EVIDENCE_PROMPT)
            if not isinstance(r, Hypothesis):
                raise RuntimeError(f"expected Hypothesis, got {type(r).__name__}: {r!r}"[:300])
            return f"parsed={r.model_dump()}"

        before = len(RESULTS)
        run_check(f"4. structured output [{method}]", structured)
        if RESULTS[before][1]:
            structured_ok.append(method)

    # ---------- summary ----------
    print("=== summary ===")
    for name, ok, _ in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"\nstructured output methods that work: {structured_ok or 'NONE'}")

    tool_ok = all(ok for name, ok, _ in RESULTS if name.startswith(("2.", "3.")))
    if not tool_ok or not structured_ok:
        print("\nRESULT: PROBLEM - send this whole output back before we write any agent code.")
        sys.exit(1)
    print("\nRESULT: OK - tool calling and structured output both work.")


if __name__ == "__main__":
    main()
