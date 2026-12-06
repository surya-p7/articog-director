"""Provider-agnostic LLM interface.

Providers only return a raw JSON object. Validation, repair and domain checks live in
`generate_structured`, so every provider gets identical safety behaviour.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from time import perf_counter
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from director.core.errors import LLMOutputInvalid, LLMOutputRetryable
from director.core.metrics import PROVIDERS, STAGES, bounded, current_metrics
from director.llm.budget import CallBudget

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class ProviderUsage:
    """Reported tokens for one returned SDK response, not a billing guarantee."""

    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass(frozen=True)
class ImageInput:
    """Normalized in-memory image. Never use an untrusted URL as a vision input."""

    asset_id: str
    media_type: str
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class LLMRequest:
    stage: str
    system: str
    user: str
    schema: type[BaseModel]
    temperature: float = 0.7
    max_tokens: int = 4096
    # Structured copy of the inputs. Real providers ignore it; the fake provider and
    # observability tooling use it.
    context: dict[str, Any] = field(default_factory=dict)
    usage_callback: Callable[[ProviderUsage], None] | None = None
    images: tuple[ImageInput, ...] = field(default=(), repr=False)


class LLMClient(Protocol):
    provider: str
    model: str

    async def complete_json(self, request: LLMRequest) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...


def _summarize(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        # Do not include input values, arbitrary field names or custom validator messages.
        return "Schema validation failed: " + ", ".join(
            str(error["type"]) for error in exc.errors(include_input=False)[:20]
        )
    text = str(exc)
    return text if len(text) <= 1500 else text[:1500] + "..."


async def generate_structured(
    client: LLMClient,
    request: LLMRequest,
    *,
    max_attempts: int = 3,
    post: Callable[[T], T] | None = None,
    budget: CallBudget | None = None,
) -> T:
    """Call the model, validate into `request.schema`, then run `post` (domain checks).

    `post` may normalise the object (return it) or raise ValueError to trigger a repair
    attempt: the error text is fed back to the model.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be positive")
    last_error: str | None = None
    for attempt in range(1, max_attempts + 1):
        current = request
        if last_error:
            current = replace(
                request,
                user=(
                    f"{request.user}\n\n---\nYour previous answer was rejected:\n{last_error}\n"
                    "Return the complete corrected JSON object."
                ),
            )
        if budget is not None:
            budget.reserve(current.stage, current.max_tokens)
        metrics = current_metrics.get()
        provider = bounded(getattr(client, "provider", ""), PROVIDERS)
        stage = bounded(request.stage, STAGES)
        usage_seen = False
        if metrics is not None:
            metrics.requested.labels(provider).inc(current.max_tokens)
            original_callback = current.usage_callback

            def capture(usage: ProviderUsage) -> None:
                nonlocal usage_seen
                if not usage_seen:
                    metrics.tokens.labels(provider, "input").inc(usage.input_tokens)
                    metrics.tokens.labels(provider, "output").inc(usage.output_tokens)
                    metrics.tokens.labels(provider, "cache_read_input").inc(usage.cache_read_input_tokens)
                    metrics.tokens.labels(provider, "cache_creation_input").inc(usage.cache_creation_input_tokens)
                    usage_seen = True
                if original_callback is not None:
                    original_callback(usage)

            current = replace(current, usage_callback=capture)
        started = perf_counter()
        outcome = "error"
        try:
            try:
                raw = await client.complete_json(current)
            except LLMOutputRetryable:
                outcome = "rejected"
                last_error = "Provider returned malformed or incomplete JSON. Return a complete JSON object."
                logger.warning("llm output rejected", extra={"fields": {"stage": stage, "attempt": attempt}})
                continue
            try:
                obj = request.schema.model_validate(raw)
                if post is not None:
                    obj = post(obj)  # type: ignore[arg-type]
                outcome = "success"
                return obj  # type: ignore[return-value]
            except ValueError as exc:
                outcome = "rejected"
                last_error = _summarize(exc)
                logger.warning("llm output rejected", extra={"fields": {"stage": stage, "attempt": attempt}})
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            if metrics is not None:
                metrics.llm.labels(stage, provider, outcome).observe(perf_counter() - started)
                metrics.usage.labels(provider, "reported" if usage_seen else "missing").inc()
    raise LLMOutputInvalid(
        f"The model could not produce a valid '{request.stage}' result after {max_attempts} attempts.",
        details={"stage": request.stage, "attempts": max_attempts},
    )
