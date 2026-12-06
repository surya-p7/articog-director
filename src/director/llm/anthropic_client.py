from __future__ import annotations

import base64
from typing import Any

from director.core.errors import LLMError, LLMOutputRetryable, LLMRefusal
from director.llm.base import LLMRequest
from director.llm.usage import report_usage


class AnthropicClient:
    provider = "anthropic"

    def __init__(self, *, api_key: str, model: str, timeout_s: float, max_retries: int) -> None:
        from anthropic import AsyncAnthropic  # lazy: optional dependency

        self.model = model
        self._client = AsyncAnthropic(api_key=api_key, timeout=timeout_s, max_retries=max_retries)

    async def complete_json(self, request: LLMRequest) -> dict[str, Any]:
        import anthropic

        # A forced tool call is the most reliable way to get schema-shaped JSON.
        tool = {
            "name": "submit_result",
            "description": f"Submit the final structured result for stage '{request.stage}'.",
            "input_schema": request.schema.model_json_schema(),
        }
        user_content: Any = request.user
        if request.images:
            user_content = [{"type": "text", "text": request.user}]
            for image in request.images:
                user_content.extend([
                    {"type": "text", "text": f"Image asset ID: {image.asset_id}"},
                    {"type": "image", "source": {
                        "type": "base64", "media_type": image.media_type,
                        "data": base64.b64encode(image.data).decode("ascii"),
                    }},
                ])
        try:
            response = await self._client.messages.create(
                model=self.model,
                max_tokens=request.max_tokens,
                temperature=request.temperature,
                system=request.system,
                messages=[{"role": "user", "content": user_content}],
                tools=[tool],
                tool_choice={"type": "tool", "name": "submit_result"},
            )
        except anthropic.APIError as exc:
            raise LLMError("Anthropic request failed.") from exc
        report_usage(request, getattr(response, "usage", None), anthropic=True)
        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason == "refusal":
            raise LLMRefusal("Anthropic refused request.")
        if stop_reason == "max_tokens":
            raise LLMOutputRetryable("Anthropic output was truncated.")
        for block in response.content:
            if block.type == "tool_use" and block.name == "submit_result" and isinstance(block.input, dict):
                return block.input
        raise LLMOutputRetryable("Anthropic returned no structured result.")

    async def aclose(self) -> None:
        await self._client.close()
