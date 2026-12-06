from __future__ import annotations

import base64
import json
from typing import Any, Literal

from director.core.errors import LLMError, LLMOutputRetryable, LLMRefusal
from director.llm.base import LLMRequest
from director.llm.usage import report_usage


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMOutputRetryable("LLM returned invalid JSON.") from exc
    if not isinstance(parsed, dict):
        raise LLMOutputRetryable("LLM returned JSON that is not an object.")
    return parsed


class OpenAIClient:
    """OpenAI Chat Completions client, also compatible with OpenRouter and other OpenAI-style endpoints."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_s: float,
        max_retries: int,
        base_url: str | None = None,
        provider: str = "openai",
        response_format_mode: Literal["json_schema", "json_object", "text"] = "json_schema",
        reasoning: bool | None = None,
        client: Any | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._response_format_mode = response_format_mode
        self._reasoning = reasoning
        if client is not None:
            self._client = client
        else:
            from openai import AsyncOpenAI  # lazy: optional dependency

            kwargs: dict[str, Any] = {
                "api_key": api_key,
                "timeout": timeout_s,
                "max_retries": max_retries,
            }
            if base_url:
                kwargs["base_url"] = base_url.rstrip("/")
            self._client = AsyncOpenAI(**kwargs)

    async def complete_json(self, request: LLMRequest) -> dict[str, Any]:
        import openai

        system_prompt = request.system
        schema = request.schema.model_json_schema()
        create_kwargs: dict[str, Any] = {
            "model": self.model,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if self._response_format_mode == "json_schema":
            create_kwargs["response_format"] = {
                "type": "json_schema",
                # strict=False: our schemas use defaults/optionals that strict mode forbids.
                "json_schema": {"name": request.stage, "schema": schema, "strict": False},
            }
        else:
            system_prompt = (
                f"{request.system}\n\nReturn ONLY a valid JSON object matching this JSON schema:\n"
                f"{json.dumps(schema)}"
            )
            if self._response_format_mode == "json_object":
                create_kwargs["response_format"] = {"type": "json_object"}

        user_content: Any = request.user
        if request.images:
            user_content = [{"type": "text", "text": request.user}]
            for image in request.images:
                encoded = base64.b64encode(image.data).decode("ascii")
                user_content.extend([
                    {"type": "text", "text": f"Image asset ID: {image.asset_id}"},
                    {"type": "image_url", "image_url": {"url": f"data:{image.media_type};base64,{encoded}"}},
                ])
        create_kwargs["messages"] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]
        if self._reasoning is not None:
            create_kwargs["extra_body"] = {"reasoning": {"enabled": self._reasoning}}

        try:
            response = await self._client.chat.completions.create(**create_kwargs)
        except openai.OpenAIError as exc:
            raise LLMError(f"{self.provider} request failed.") from exc

        report_usage(request, getattr(response, "usage", None))
        if not response.choices:
            raise LLMOutputRetryable("LLM returned no choices.")
        choice = response.choices[0]
        refusal = getattr(choice.message, "refusal", None)
        if refusal or getattr(choice, "finish_reason", None) == "content_filter":
            raise LLMRefusal(f"{self.provider} refused request.")
        content = choice.message.content or ""
        if getattr(choice, "finish_reason", None) == "length":
            raise LLMOutputRetryable(
                f"{self.provider} output was truncated (max_tokens={request.max_tokens})."
            )
        return _parse_json_object(content)

    async def aclose(self) -> None:
        await self._client.close()
