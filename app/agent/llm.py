"""Chat model factory. The model is created lazily so importing the app never needs network or a key.

Only structured output is used (function_calling method). Native multi-turn tool calling is NOT used:
Gemini 3.x through the OpenAI-compatible endpoint rejects tool results without a thought_signature,
and ChatOpenAI does not send it back. To change provider, change only this file.
"""
from functools import lru_cache

from langchain_openai import ChatOpenAI

from ..config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL


@lru_cache(maxsize=1)
def _chat_model() -> ChatOpenAI:
    return ChatOpenAI(
        model=LLM_MODEL,
        api_key=LLM_API_KEY,
        base_url=LLM_BASE_URL,
        max_tokens=4000,  # generous: hidden "thinking" tokens can count against this
        timeout=60,
        max_retries=1,
    )


def get_structured(schema):
    """A runnable that takes a prompt string and returns an instance of `schema`."""
    return _chat_model().with_structured_output(schema, method="function_calling")
