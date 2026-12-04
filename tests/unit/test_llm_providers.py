"""Provider failover: no network, no real LLM."""
from types import SimpleNamespace

import httpx
import pytest
from openai import APIConnectionError, APIStatusError, APITimeoutError

from app.llm_providers import (
    FailoverOpenAI, Provider, ProviderChain, build_providers, is_retryable,
)


def status_error(code, message="boom"):
    request = httpx.Request("POST", "https://example.test/v1/chat/completions")
    return APIStatusError(message, response=httpx.Response(code, request=request), body=None)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def chain_of(*names, clock=None, breaker=60):
    providers = [Provider(name=n, base_url=None, api_key="k", model=f"{n}-model") for n in names]
    return ProviderChain(providers, breaker_seconds=breaker, clock=clock or Clock())


P = {"base_url": "https://a.test/v1", "api_key": "k1", "model": "m1"}
F = {"base_url": "https://b.test/v1", "api_key": "k2", "model": "m2"}
F2 = {"base_url": "https://c.test/v1", "api_key": "k3", "model": "m3"}
F3 = {"base_url": "http://localhost:11434/v1", "api_key": "ollama", "model": "m4"}


def names(providers):
    return [p.name for p in providers]


# ---- is_retryable ---------------------------------------------------------

@pytest.mark.parametrize("code", [402, 408, 429, 500, 502, 503, 504, 529])
def test_busy_or_down_statuses_are_retryable(code):
    assert is_retryable(status_error(code))


@pytest.mark.parametrize("code", [400, 401, 403, 404, 422])
def test_config_errors_are_not_retryable(code):
    assert not is_retryable(status_error(code))


def test_connection_and_timeout_errors_are_retryable():
    request = httpx.Request("POST", "https://example.test")
    assert is_retryable(APIConnectionError(request=request))
    assert is_retryable(APITimeoutError(request=request))


def test_high_demand_message_without_status_is_retryable():
    assert is_retryable(RuntimeError("The model is experiencing high demand"))
    assert not is_retryable(ValueError("bad json"))


# ---- the chain ------------------------------------------------------------

def test_first_provider_answers_when_healthy():
    chain = chain_of("primary", "fallback")
    calls = []

    def fn(p):
        calls.append(p.name)
        return f"answer from {p.name}"

    assert chain.run(fn) == "answer from primary"
    assert calls == ["primary"]
    assert [(e["provider"], e["ok"]) for e in chain.drain_events()] == [("primary", True)]


def test_busy_primary_fails_over_and_is_skipped_until_the_breaker_expires():
    clock = Clock()
    chain = chain_of("primary", "fallback", clock=clock, breaker=60)
    calls = []

    def fn(p):
        calls.append(p.name)
        if p.name == "primary":
            raise status_error(503, "model is experiencing high demand")
        return "ok"

    assert chain.run(fn) == "ok"
    assert calls == ["primary", "fallback"]
    events = chain.drain_events()
    assert [(e["provider"], e["ok"], e["retryable"]) for e in events] == [
        ("primary", False, True), ("fallback", True, None)]

    calls.clear()
    assert chain.run(fn) == "ok"
    assert calls == ["fallback"]                      # primary is skipped during the breaker window

    clock.advance(61)
    calls.clear()
    chain.run(fn)
    assert calls == ["primary", "fallback"]           # tried again once the window has passed


def test_non_retryable_error_is_raised_and_does_not_trip_the_provider():
    chain = chain_of("primary", "fallback")

    def fn(p):
        raise status_error(401, "bad key")

    with pytest.raises(APIStatusError):
        chain.run(fn)
    events = chain.drain_events()
    assert [(e["provider"], e["retryable"]) for e in events] == [("primary", False)]   # fallback not tried

    called = []
    chain.run(lambda p: called.append(p.name) or "ok")
    assert called == ["primary"]                      # primary was not tripped


def test_all_providers_failing_raises_the_last_error():
    chain = chain_of("primary", "fallback")

    def fn(p):
        raise status_error(429 if p.name == "primary" else 503, p.name)

    with pytest.raises(APIStatusError) as exc:
        chain.run(fn)
    assert "fallback" in str(exc.value)


def test_when_everything_is_tripped_providers_are_still_tried():
    chain = chain_of("primary", "fallback")

    def failing(p):
        raise status_error(503)

    with pytest.raises(APIStatusError):
        chain.run(failing)
    assert chain.run(lambda p: p.name) == "primary"   # both were tripped, yet a healthy one still gets a chance


def test_status_hides_keys_and_shows_the_breaker():
    clock = Clock()
    chain = ProviderChain(build_providers("failover", P, F), breaker_seconds=60, clock=clock)

    def fn(p):
        if p.name == "primary":
            raise status_error(503)
        return "ok"

    chain.run(fn)
    status = chain.status()
    assert "k1" not in str(status) and "k2" not in str(status)
    primary = next(p for p in status["providers"] if p["name"] == "primary")
    assert primary["host"] == "a.test"
    assert primary["tripped_for_seconds"] == 60


# ---- the two adapters -----------------------------------------------------

def test_failover_client_uses_each_providers_own_model():
    seen = []

    def make_client(name, fail):
        def create(**kwargs):
            seen.append((name, kwargs["model"]))
            if fail:
                raise status_error(503)
            message = SimpleNamespace(content="hi")
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    chain = chain_of("primary", "fallback")
    chain.providers[0]._client = make_client("primary", True)
    chain.providers[1]._client = make_client("fallback", False)
    client = FailoverOpenAI(lambda: chain)

    reply = client.chat.completions.create(
        model="ignored", messages=[{"role": "user", "content": "x"}], max_tokens=5)

    assert reply.choices[0].message.content == "hi"
    assert seen == [("primary", "primary-model"), ("fallback", "fallback-model")]


def test_structured_runnable_fails_over_to_the_next_chat_model():
    class FakeModel:
        def __init__(self, fail):
            self.fail = fail

        def with_structured_output(self, schema, method):
            assert method == "function_calling"
            return SimpleNamespace(invoke=self._invoke)

        def _invoke(self, prompt):
            if self.fail:
                raise status_error(529)
            return {"answer": prompt}

    chain = chain_of("primary", "fallback")
    chain.providers[0]._chat_model = FakeModel(fail=True)
    chain.providers[1]._chat_model = FakeModel(fail=False)

    assert chain.structured(dict).invoke("p") == {"answer": "p"}


# ---- building from settings ----------------------------------------------

def test_build_providers_modes():
    assert names(build_providers("failover", P, F)) == ["primary", "fallback"]
    assert names(build_providers("primary", P, F)) == ["primary"]
    assert names(build_providers("fallback", P, F)) == ["fallback"]
    assert names(build_providers("failover", P, None)) == ["primary"]
    assert names(build_providers("failover", None, F)) == ["fallback"]


def test_build_providers_rejects_bad_settings():
    with pytest.raises(ValueError):
        build_providers("fallback", P, None)
    with pytest.raises(ValueError):
        build_providers("sideways", P, F)
    with pytest.raises(ValueError):
        build_providers("failover", None, None)


def test_only_the_last_provider_retries_inside_the_sdk():
    providers = build_providers("failover", P, F)
    assert [p.max_retries for p in providers] == [0, 1]

def test_second_fallback_comes_last_and_can_be_pinned():
    assert names(build_providers("failover", P, F, F2)) == ["primary", "fallback", "fallback2"]
    assert names(build_providers("fallback2", P, F, F2)) == ["fallback2"]
    assert [p.max_retries for p in build_providers("failover", P, F, F2)] == [0, 0, 1]
    with pytest.raises(ValueError):
        build_providers("fallback2", P, F, None)

def test_third_fallback_and_local_timeout():
    providers = build_providers("failover", P, F, F2, F3)
    assert [p.name for p in providers] == ["primary", "fallback", "fallback2", "fallback3"]
    assert [p.max_retries for p in providers] == [0, 0, 0, 1]
    assert [p.timeout for p in providers] == [60.0, 60.0, 60.0, 300.0]   # only the localhost one waits longer
    assert [p.name for p in build_providers("fallback3", P, F, F2, F3)] == ["fallback3"]