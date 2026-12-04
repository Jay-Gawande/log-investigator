"""Structured-output LLM access for the agent, with provider failover (see app/llm_providers.py).

Only structured output is used. Native multi-turn tool calling is NOT used: Gemini 3.x through the
OpenAI-compatible endpoint rejects tool results without a thought_signature.
"""
from ..llm_providers import get_chain


def get_structured(schema):
    """A runnable: .invoke(prompt) -> instance of `schema`, from the first healthy provider."""
    return get_chain().structured(schema)