from __future__ import annotations

from director.core.config import Settings
from director.llm.base import LLMClient
from director.llm.fake import FakeLLMClient

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def build_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "fake":
        return FakeLLMClient()
    if settings.llm_provider == "anthropic":
        from director.llm.anthropic_client import AnthropicClient

        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required when DIRECTOR_LLM_PROVIDER=anthropic")
        return AnthropicClient(
            api_key=settings.anthropic_api_key.get_secret_value(),
            model=settings.llm_model,
            timeout_s=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
        )
    if settings.llm_provider in ("openai", "openrouter"):
        from director.llm.openai_client import OpenAIClient

        if settings.llm_provider == "openrouter":
            secret = settings.openrouter_api_key or settings.openai_api_key
            if not secret:
                raise ValueError(
                    "OPENROUTER_API_KEY (or OPENAI_API_KEY) is required when DIRECTOR_LLM_PROVIDER=openrouter"
                )
            base_url = settings.llm_base_url or OPENROUTER_BASE_URL
        else:
            secret = settings.openai_api_key
            if not secret:
                raise ValueError("OPENAI_API_KEY is required when DIRECTOR_LLM_PROVIDER=openai")
            base_url = settings.llm_base_url

        return OpenAIClient(
            api_key=secret.get_secret_value(),
            model=settings.llm_model,
            base_url=base_url,
            timeout_s=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
            provider=settings.llm_provider,
            response_format_mode=settings.llm_response_format,
            reasoning=settings.llm_reasoning,
        )
    raise ValueError(f"Unknown LLM provider: {settings.llm_provider}")
