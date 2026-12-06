import base64
import sys
from types import SimpleNamespace

from pydantic import BaseModel

from director.llm.anthropic_client import AnthropicClient
from director.llm.base import ImageInput, LLMRequest
from director.llm.openai_client import OpenAIClient


class Sample(BaseModel):
    title: str


def request():
    return LLMRequest("inspect_assets", "sys", "user", Sample, images=(ImageInput("a", "image/png", b"fixture"),))


async def test_openai_inline_image(monkeypatch):
    seen = {}

    async def create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(
            finish_reason="stop", message=SimpleNamespace(content='{"title":"ok"}', refusal=None)
        )])

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAIError=RuntimeError))
    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    client = OpenAIClient(api_key="k", model="m", timeout_s=1, max_retries=0, client=sdk)
    assert await client.complete_json(request()) == {"title": "ok"}
    content = seen["messages"][1]["content"]
    assert content[-1]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(b"fixture").decode()


async def test_anthropic_inline_image(monkeypatch):
    seen = {}

    async def create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(stop_reason="tool_use", content=[
            SimpleNamespace(type="tool_use", name="submit_result", input={"title": "ok"})
        ])

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(
        APIError=RuntimeError, AsyncAnthropic=lambda **kw: SimpleNamespace(messages=SimpleNamespace(create=create))
    ))
    client = AnthropicClient(api_key="k", model="m", timeout_s=1, max_retries=0)
    assert await client.complete_json(request()) == {"title": "ok"}
    source = seen["messages"][0]["content"][-1]["source"]
    assert source == {"type": "base64", "media_type": "image/png", "data": base64.b64encode(b"fixture").decode()}
