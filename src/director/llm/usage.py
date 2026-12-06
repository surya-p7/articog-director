"""Normalize SDK usage without guessing missing input or output totals."""
from __future__ import annotations

from typing import Any

from director.llm.base import LLMRequest, ProviderUsage


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def report_usage(request: LLMRequest, usage: Any, *, anthropic: bool = False) -> None:
    if request.usage_callback is None or usage is None:
        return
    if anthropic:
        input_tokens = _count(getattr(usage, "input_tokens", None))
        output_tokens = _count(getattr(usage, "output_tokens", None))
        cache_read = _count(getattr(usage, "cache_read_input_tokens", None)) or 0
        cache_creation = _count(getattr(usage, "cache_creation_input_tokens", None)) or 0
        if input_tokens is not None:
            input_tokens += cache_read + cache_creation
    else:
        input_tokens = _count(getattr(usage, "prompt_tokens", None))
        output_tokens = _count(getattr(usage, "completion_tokens", None))
        details = getattr(usage, "prompt_tokens_details", None)
        cache_read = _count(getattr(details, "cached_tokens", None)) or 0
        cache_creation = 0
    if input_tokens is None or output_tokens is None:
        return
    request.usage_callback(ProviderUsage(input_tokens, output_tokens, cache_read, cache_creation))
