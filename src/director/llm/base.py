"""Provider-agnostic LLM interface.

Providers only return a raw JSON object. Validation, repair and domain checks live in
`generate_structured`, so every provider gets identical safety behaviour.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from director.core.errors import LLMOutputInvalid

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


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


class LLMClient(Protocol):
    provider: str
    model: str

    async def complete_json(self, request: LLMRequest) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...


def _summarize(exc: Exception) -> str:
    text = str(exc)
    return text if len(text) <= 1500 else text[:1500] + "..."


async def generate_structured(
    client: LLMClient,
    request: LLMRequest,
    *,
    max_attempts: int = 3,
    post: Callable[[T], T] | None = None,
) -> T:
    """Call the model, validate into `request.schema`, then run `post` (domain checks).

    `post` may normalise the object (return it) or raise ValueError to trigger a repair
    attempt: the error text is fed back to the model.
    """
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
        raw = await client.complete_json(current)
        try:
            obj = request.schema.model_validate(raw)
            if post is not None:
                obj = post(obj)  # type: ignore[arg-type]
            return obj  # type: ignore[return-value]
        except ValueError as exc:  # pydantic.ValidationError is a ValueError
            last_error = _summarize(exc)
            logger.warning(
                "llm output rejected",
                extra={"fields": {"stage": request.stage, "attempt": attempt, "error": last_error[:300]}},
            )
    raise LLMOutputInvalid(
        f"The model could not produce a valid '{request.stage}' result after {max_attempts} attempts.",
        details=last_error,
    )
