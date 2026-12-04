"""LLM provider failover, shared by the old pipeline (investigator/hypothesis.py) and the agent.

Providers are OpenAI-compatible endpoints (Gemini, the Hugging Face router, OpenRouter, Ollama, ...).
Configuration (see config.py / .env):
    primary  = LLM_BASE_URL / LLM_API_KEY / LLM_MODEL
    fallback = LLM_FALLBACK_BASE_URL / LLM_FALLBACK_API_KEY / LLM_FALLBACK_MODEL   (optional)
    LLM_MODE = failover (default) | primary (never use the fallback) | fallback (only use the fallback)

Behaviour:
  - providers are tried in order; the first that answers wins
  - only "busy or down" errors fail over (429, 5xx incl. 529, 402, 408, 409, timeouts, connection errors,
    "high demand" messages). Config/bug errors (400, 401, 403, 404, 422...) are raised immediately,
    so a wrong key or model name is never hidden by the fallback
  - a provider that failed is skipped for LLM_BREAKER_SECONDS, so every call does not wait for a timeout
  - every call is recorded as an event (which provider/model answered), so the evaluation can report it
"""
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from types import SimpleNamespace
from urllib.parse import urlparse

from openai import APIConnectionError, APITimeoutError, OpenAI, LengthFinishReasonError
from langchain_core.exceptions import OutputParserException
from pydantic import ValidationError

from . import config

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {402, 408, 409, 429}   # plus every 5xx
BUSY_WORDS = ("high demand", "overloaded", "temporarily unavailable")
MODES = ("failover", "primary", "fallback", "fallback2", "fallback3")


def is_retryable(ex) -> bool:
    """True when the error means 'this provider is busy or down right now'."""
    if isinstance(ex, (APIConnectionError, APITimeoutError)):
        return True
    status = getattr(ex, "status_code", None)
    if isinstance(status, int) and (status in RETRYABLE_STATUS or status >= 500):
        return True
    return any(word in str(ex).lower() for word in BUSY_WORDS)


@dataclass
class Provider:
    name: str                       # "primary", "fallback", "fallback2" or "fallback3"
    base_url: str | None
    api_key: str | None
    model: str
    max_retries: int = 0            # SDK-level retries; 0 for providers that have a successor
    _client: object = field(default=None, repr=False)
    _chat_model: object = field(default=None, repr=False)

    @property
    def host(self) -> str:
        return urlparse(self.base_url).netloc if self.base_url else "(default)"

    @property
    def is_local(self) -> bool:
        return self.host.startswith(("localhost", "127.0.0.1"))

    @property
    def timeout(self) -> float:
        """Seconds to wait for one call. Local servers (Ollama) can be slow, especially on CPU, so they get longer."""
        return 300.0 if self.is_local else 60.0

    def extra_body(self) -> dict:
        """Ollama: turn thinking off. Qwen3-style models otherwise burn max_tokens on hidden reasoning and return ''."""
        return {"reasoning_effort": "none"} if self.is_local else {}

    def openai_client(self):
        if self._client is None:
            self._client = OpenAI(base_url=self.base_url, api_key=self.api_key,
                                  timeout=self.timeout, max_retries=self.max_retries)
        return self._client

    def chat_model(self):
        if self._chat_model is None:
            from langchain_openai import ChatOpenAI

            kwargs = {"extra_body": self.extra_body()} if self.is_local else {}
            self._chat_model = ChatOpenAI(
                model=self.model,
                api_key=self.api_key,
                base_url=self.base_url,
                max_tokens=1000 if self.is_local else 4000,
                temperature=0,
                timeout=self.timeout,
                max_retries=self.max_retries,
                **kwargs,
            )
        return self._chat_model
    
class ProviderChain:
    def __init__(self, providers, breaker_seconds=60.0, mode="failover", clock=time.monotonic):
        if not providers:
            raise ValueError("no LLM providers configured")
        self.providers = list(providers)
        self.breaker_seconds = breaker_seconds
        self.mode = mode
        self._clock = clock
        self._tripped = {}                      # provider name -> time when it may be tried again
        self._events = deque(maxlen=1000)
        self._lock = threading.Lock()

    # ---- core

    def _usable(self):
        now = self._clock()
        with self._lock:
            usable = [p for p in self.providers if self._tripped.get(p.name, 0) <= now]
        return usable or list(self.providers)   # everything tripped: try them all anyway

    def _record(self, provider, ok, error=None, retryable=None):
        with self._lock:
            self._events.append({
                "provider": provider.name, "model": provider.model, "ok": ok,
                "retryable": retryable, "error": error, "at": time.time(),
            })

    def run(self, fn):
        """Call fn(provider) on each usable provider in order; return the first success."""
        last_error = None
        for provider in self._usable():
            try:
                result = fn(provider)
            except Exception as ex:  # noqa: BLE001
                message = f"{type(ex).__name__}: {ex}"
                if not is_retryable(ex):
                    self._record(provider, False, message, retryable=False)
                    raise
                with self._lock:
                    self._tripped[provider.name] = self._clock() + self.breaker_seconds
                self._record(provider, False, message, retryable=True)
                log.warning("LLM provider %s (%s) failed, trying next: %s",
                            provider.name, provider.model, message[:200])
                last_error = ex
                continue
            self._record(provider, True)
            return result
        raise last_error

    # ---- helpers for callers

    def structured(self, schema):
        """A runnable: .invoke(prompt) -> instance of `schema`, from the first healthy provider."""
        return _Structured(self, schema)

    def drain_events(self):
        """Return and clear the recorded call events (used by the evaluation)."""
        with self._lock:
            events = list(self._events)
            self._events.clear()
        return events

    def status(self):
        now = self._clock()
        with self._lock:
            tripped = dict(self._tripped)
        return {
            "mode": self.mode,
            "breaker_seconds": self.breaker_seconds,
            "providers": [
                {"name": p.name, "model": p.model, "host": p.host,
                 "tripped_for_seconds": max(0, round(tripped.get(p.name, 0) - now))}
                for p in self.providers
            ],
        }


STRUCTURED_RETRIES = 2
RETRY_NUDGE = ("\n\nYour previous reply could not be parsed. Reply with ONLY the requested structured "
               "object, using the exact field names and allowed values.")


def structured_method(provider) -> str:
    choice = (config.LLM_STRUCTURED_METHOD or "auto").lower()
    if choice != "auto":
        return choice
    # json_schema = grammar-constrained decoding on Ollama: far more reliable for small local models
    return "json_schema" if provider.is_local else "function_calling"


class _Structured:
    def __init__(self, chain, schema, retries=STRUCTURED_RETRIES):
        self._chain = chain
        self._schema = schema
        self._retries = retries

    def _once(self, provider, prompt):
        model = provider.chat_model().with_structured_output(
            self._schema, method=structured_method(provider))
        return model.invoke(prompt)

    def invoke(self, prompt):
        last = None
        for i in range(self._retries + 1):
            # temperature is 0, so an identical retry would repeat the same mistake: nudge the prompt
            text = prompt if i == 0 else prompt + RETRY_NUDGE
            try:
                out = self._chain.run(lambda p: self._once(p, text))
            except (OutputParserException, ValidationError, LengthFinishReasonError) as ex:
                last = ex
                continue
            if out is not None:        # function-calling returns None when the model emitted no tool call
                return out
            last = ValueError("model returned no structured output")
        raise last


class FailoverOpenAI:
    """Drop-in for the OpenAI client as used by investigator/hypothesis.py: client.chat.completions.create(...).
    The `model` argument is replaced by the model of whichever provider is being tried."""

    def __init__(self, chain_factory=None):
        self._chain_factory = chain_factory or get_chain
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        chain = self._chain_factory()

        def call(p):
            args = {**kwargs, "model": p.model}
            body = {**p.extra_body(), **(kwargs.get("extra_body") or {})}
            if body:
                args["extra_body"] = body
            return p.openai_client().chat.completions.create(**args)

        return chain.run(call)


# ------------------------------------------------------------------ building the chain

def _configured(settings) -> bool:
    return bool(settings and settings.get("model"))


def build_providers(mode, primary, fallback, fallback2=None, fallback3=None):
    """Each argument: dict with base_url, api_key, model; or None when not configured."""
    mode = (mode or "failover").lower()
    if mode not in MODES:
        raise ValueError(f"LLM_MODE must be one of {MODES}, got {mode!r}")

    slots = [("primary", primary), ("fallback", fallback),
             ("fallback2", fallback2), ("fallback3", fallback3)]
    chosen = [(name, s) for name, s in slots
              if (mode == "failover" or mode == name) and _configured(s)]
    if not chosen:
        raise ValueError(f"LLM_MODE={mode} but the needed settings are missing "
                         "(LLM_*, LLM_FALLBACK_*, LLM_FALLBACK2_*, LLM_FALLBACK3_*)")

    return [
        Provider(name=name, base_url=s.get("base_url"), api_key=s.get("api_key"), model=s["model"],
                 max_retries=1 if i == len(chosen) - 1 else 0)
        for i, (name, s) in enumerate(chosen)
    ]

@lru_cache(maxsize=1)
def get_chain() -> ProviderChain:
    primary = {"base_url": config.LLM_BASE_URL, "api_key": config.LLM_API_KEY, "model": config.LLM_MODEL}
    fallback = {"base_url": config.LLM_FALLBACK_BASE_URL, "api_key": config.LLM_FALLBACK_API_KEY,
                "model": config.LLM_FALLBACK_MODEL}
    fallback2 = {"base_url": config.LLM_FALLBACK2_BASE_URL, "api_key": config.LLM_FALLBACK2_API_KEY,
                 "model": config.LLM_FALLBACK2_MODEL}
    fallback3 = {"base_url": config.LLM_FALLBACK3_BASE_URL, "api_key": config.LLM_FALLBACK3_API_KEY,
                 "model": config.LLM_FALLBACK3_MODEL}
    providers = build_providers(config.LLM_MODE, primary, fallback, fallback2, fallback3)
    return ProviderChain(providers, breaker_seconds=config.LLM_BREAKER_SECONDS, mode=config.LLM_MODE)