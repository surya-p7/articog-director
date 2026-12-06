from argparse import Namespace
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from director.core.config import Settings
from director.evaluation.benchmark import CountingClient, live_preflight
from director.evaluation.blind_review import build_review
from director.llm.base import LLMRequest
from director.llm.fake import FakeLLMClient
from director.llm.usage import report_usage


class Sample(BaseModel):
    title: str


def test_openai_usage_reports_cached_tokens_without_double_counting():
    seen = []
    req = LLMRequest("test", "sys", "user", Sample, usage_callback=seen.append)
    report_usage(req, SimpleNamespace(prompt_tokens=120, completion_tokens=20,
                                      prompt_tokens_details=SimpleNamespace(cached_tokens=30)))
    assert seen[0].input_tokens == 120
    assert seen[0].output_tokens == 20
    assert seen[0].cache_read_input_tokens == 30


def test_anthropic_usage_includes_cache_input():
    seen = []
    req = LLMRequest("test", "sys", "user", Sample, usage_callback=seen.append)
    report_usage(req, SimpleNamespace(input_tokens=10, output_tokens=20,
                                      cache_read_input_tokens=30, cache_creation_input_tokens=40),
                 anthropic=True)
    assert seen[0].input_tokens == 80
    assert seen[0].cache_creation_input_tokens == 40


def test_missing_usage_is_not_zero_usage():
    seen = []
    req = LLMRequest("test", "sys", "user", Sample, usage_callback=seen.append)
    report_usage(req, SimpleNamespace(prompt_tokens=30))
    report_usage(req, None)
    assert not seen


class UsageClient(FakeLLMClient):
    provider = "mock-real"

    async def complete_json(self, request):
        report_usage(request, SimpleNamespace(prompt_tokens=5, completion_tokens=2))
        return {"title": "test"}


async def test_counting_client_collects_provider_usage():
    client = CountingClient(UsageClient())
    await client.complete_json(LLMRequest("test", "sys", "user", Sample))
    assert client.calls == 1
    assert client.usage[0].input_tokens == 5


def test_live_preflight_requires_explicit_sufficient_caps():
    settings = Settings(_env_file=None)
    args = Namespace(limit=1, max_live_calls=24, max_live_output_tokens=98000)
    with pytest.raises(ValueError, match="explicit caps"):
        live_preflight(args, settings, 1)
    args.max_live_calls = 25
    assert live_preflight(args, settings, 1) == {
        "worst_case_logical_calls": 25, "worst_case_requested_output_tokens": 98000
    }


def test_review_export_rejects_fake_and_separates_arm_key():
    with pytest.raises(ValueError, match="live LLM"):
        build_review({"mode": "offline_fake"}, 1)
    job = {"model_id": "test", "duration_seconds": 4, "prompt": "one prompt"}
    report = {"mode": "live_llm", "generation_manifest": [
        {"case_id": "case-1", "jobs": {"v1": job, "v2": job | {"prompt": "other prompt"}}}
    ]}
    tasks, key = build_review(report, 1)
    assert (tasks, key) == build_review(report, 1)
    assert set(key.values()) == {"v1", "v2"}
    assert all(set(c) == {"id", "prompt"} for c in tasks[0]["candidates"])
    assert all(c["id"] in key for c in tasks[0]["candidates"])
