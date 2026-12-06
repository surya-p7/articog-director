from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from director.core.config import Settings
from director.core.errors import LLMError, LLMOutputInvalid
from director.llm.base import LLMRequest
from director.llm.factory import OPENROUTER_BASE_URL, build_llm
from director.llm.openai_client import OpenAIClient


class _Sample(BaseModel):
    title: str


def _install_fake_openai(monkeypatch, *, response=None, error_msg: str | None = None):
    captured: dict = {}

    class FakeOpenAIError(Exception):
        pass

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            captured["init"] = kwargs
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            captured["create"] = kwargs
            if error_msg is not None:
                raise FakeOpenAIError(error_msg)
            return response

        async def close(self):
            captured["closed"] = True

    fake_mod = SimpleNamespace(AsyncOpenAI=FakeAsyncOpenAI, OpenAIError=FakeOpenAIError)
    monkeypatch.setitem(sys.modules, "openai", fake_mod)
    return captured


def _req() -> LLMRequest:
    return LLMRequest(stage="understand", system="sys", user="usr", schema=_Sample)


def test_settings_accepts_openrouter_and_custom_base_url():
    s = Settings(
        _env_file=None,
        llm_provider="openrouter",
        llm_model="nvidia/nemotron-3.5-super-vl:free",
        llm_base_url="https://openrouter.ai/api/v1",
        llm_response_format="json_object",
        llm_reasoning=False,
        openrouter_api_key="sk-or-test",
    )
    assert s.llm_provider == "openrouter"
    assert s.llm_base_url == "https://openrouter.ai/api/v1"
    assert s.llm_reasoning is False
    assert s.openrouter_api_key is not None


def test_build_llm_openrouter_defaults_base_url_and_accepts_openai_key_fallback(monkeypatch):
    captured = _install_fake_openai(monkeypatch)
    settings = Settings(
        _env_file=None,
        llm_provider="openrouter",
        llm_model="nvidia/nemotron-3.5-super-vl:free",
        openai_api_key="sk-or-fallback",
    )
    client = build_llm(settings)
    assert isinstance(client, OpenAIClient)
    assert client.provider == "openrouter"
    assert captured["init"]["api_key"] == "sk-or-fallback"
    assert captured["init"]["base_url"] == OPENROUTER_BASE_URL


def test_build_llm_openai_passes_custom_base_url_and_reasoning(monkeypatch):
    captured = _install_fake_openai(monkeypatch)
    settings = Settings(
        _env_file=None,
        llm_provider="openai",
        llm_model="custom-model",
        llm_base_url="https://example.invalid/v1/",
        llm_reasoning=False,
        openai_api_key="sk-test",
    )
    client = build_llm(settings)
    assert client.provider == "openai"
    assert captured["init"]["base_url"] == "https://example.invalid/v1"


def test_build_llm_missing_keys_raise():
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        build_llm(Settings(_env_file=None, llm_provider="openrouter"))
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_llm(Settings(_env_file=None, llm_provider="openai"))


async def test_openai_client_parses_fenced_json_in_text_mode_with_reasoning_disabled(monkeypatch):
    resp = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content='```json\n{"title": "Summer Ad"}\n```', refusal=None),
            )
        ]
    )
    captured = _install_fake_openai(monkeypatch, response=resp)
    client = OpenAIClient(
        api_key="k",
        model="nvidia/nemotron-3.5-super-vl:free",
        timeout_s=30.0,
        max_retries=1,
        base_url="https://openrouter.ai/api/v1",
        provider="openrouter",
        response_format_mode="text",
        reasoning=False,
    )
    out = await client.complete_json(_req())
    assert out == {"title": "Summer Ad"}
    assert "response_format" not in captured["create"]
    assert captured["create"]["extra_body"] == {"reasoning": {"enabled": False}}
    assert "JSON schema" in captured["create"]["messages"][0]["content"]
    await client.aclose()
    assert captured["closed"] is True


async def test_openai_client_reports_length_truncation_and_refusal(monkeypatch):
    resp_len = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="", refusal=None))]
    )
    _install_fake_openai(monkeypatch, response=resp_len)
    client = OpenAIClient(api_key="k", model="m", timeout_s=10.0, max_retries=0, provider="openrouter")
    with pytest.raises(LLMOutputInvalid, match="truncated"):
        await client.complete_json(_req())

    resp_refusal = SimpleNamespace(
        choices=[
            SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=None, refusal="blocked"))
        ]
    )
    _install_fake_openai(monkeypatch, response=resp_refusal)
    client2 = OpenAIClient(api_key="k", model="m", timeout_s=10.0, max_retries=0)
    with pytest.raises(LLMOutputInvalid, match="refused"):
        await client2.complete_json(_req())


async def test_openai_client_wraps_sdk_errors_as_llm_error(monkeypatch):
    _install_fake_openai(monkeypatch, error_msg="boom")
    client = OpenAIClient(api_key="k", model="m", timeout_s=10.0, max_retries=0, provider="openrouter")
    with pytest.raises(LLMError, match="openrouter request failed"):
        await client.complete_json(_req())


async def test_parse_json_non_object_raises_invalid(monkeypatch):
    resp = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=json.dumps([1, 2]), refusal=None)
            )
        ]
    )
    _install_fake_openai(monkeypatch, response=resp)
    client = OpenAIClient(api_key="k", model="m", timeout_s=10.0, max_retries=0)
    with pytest.raises(LLMOutputInvalid, match="not an object"):
        await client.complete_json(_req())


async def test_provider_error_details_are_sanitized(monkeypatch):
    _install_fake_openai(monkeypatch, error_msg="private-provider-secret")
    client = OpenAIClient(api_key="k", model="m", timeout_s=10.0, max_retries=0)
    with pytest.raises(LLMError) as caught:
        await client.complete_json(_req())
    assert "private-provider-secret" not in str(caught.value)
    assert caught.value.details is None


async def test_nonempty_truncated_json_is_rejected(monkeypatch):
    response = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content='{"title":"x"}'))]
    )
    _install_fake_openai(monkeypatch, response=response)
    client = OpenAIClient(api_key="k", model="m", timeout_s=10.0, max_retries=0)
    with pytest.raises(LLMOutputInvalid, match="truncated"):
        await client.complete_json(_req())
