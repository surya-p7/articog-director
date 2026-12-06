from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from director.api.middleware import metric_route
from director.app import create_app
from director.core.config import Settings
from director.core.metrics import Metrics, current_metrics
from director.llm.base import LLMRequest, generate_structured
from director.llm.usage import report_usage

TOKEN = "test-metrics-token-long"


def test_enabled_metrics_require_secret():
    with pytest.raises(ValueError, match="DIRECTOR_METRICS_TOKEN"):
        Settings(_env_file=None, metrics_enabled=True)


async def test_metrics_disabled(client):
    assert (await client.get("/metrics")).status_code == 404


async def test_authenticated_metrics_and_bounded_labels(settings, idea, headers):
    cfg = Settings(_env_file=None, env="test", api_keys=settings.api_keys,
                   metrics_enabled=True, metrics_token=TOKEN)
    app = create_app(cfg)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/metrics")).status_code == 401
        assert (await client.get("/metrics", headers=headers)).status_code == 401
        keyed = headers | {"Idempotency-Key": "private-key-test"}
        first = await client.post("/v1/plans", json=idea, headers=keyed)
        assert first.status_code == 201
        assert (await client.post("/v1/plans", json=idea, headers=keyed)).status_code == 201
        plan_id = first.json()["id"]
        assert (await client.get(f"/v1/plans/{plan_id}", headers=headers)).status_code == 200
        assert (await client.post(f"/v1/plans/{plan_id}/recompile", json={"target_model": "seedance-2.0"}, headers=headers)).status_code == 201
        assert (await client.get("/v1/models", headers=headers)).status_code == 200
        assert (await client.get("/private-path-value")).status_code == 404
        response = await client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 200
        data = response.text
        assert 'director_http_requests_total{method="GET",route="/v1/plans/{plan_id}",status="2xx"} 1.0' in data
        assert 'director_http_requests_total{method="POST",route="/v1/plans",status="2xx"} 2.0' in data
        assert 'director_http_requests_total{method="POST",route="/v1/plans/{plan_id}/recompile",status="2xx"} 1.0' in data
        assert 'director_http_requests_total{method="GET",route="/v1/models",status="2xx"} 1.0' in data
        assert 'director_http_requests_total{method="GET",route="other",status="4xx"} 1.0' in data
        assert 'director_idempotency_replays_total{operation="create"} 1.0' in data
        assert 'director_llm_usage_responses_total{availability="missing",provider="fake"} 2.0' in data
        assert 'director_stage_duration_seconds_count{outcome="success",stage="plan"} 1.0' in data
        for secret in (plan_id, "private-path-value", "private-key-test", TOKEN, idea["idea"], "files.articog.in"):
            assert secret not in data


async def test_admission_rejections_visible(settings, idea, headers):
    cfg = Settings(_env_file=None, env="test", api_keys=settings.api_keys, metrics_enabled=True,
                   metrics_token=TOKEN, admission_enabled=True, tenant_requests_per_minute=1)
    app = create_app(cfg)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/v1/plans", json=idea, headers=headers)).status_code == 201
        response = await client.post("/v1/plans", json=idea, headers=headers)
        assert response.status_code == 429
        data = (await client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})).text
        assert 'director_admission_rejections_total{reason="tenant_rate_limit"} 1.0' in data


class Sample(BaseModel):
    name: str


class ReportedClient:
    provider = "openai"

    def __init__(self):
        self.calls = 0

    async def complete_json(self, request):
        self.calls += 1
        report_usage(request, SimpleNamespace(prompt_tokens=20, completion_tokens=5))
        return {} if self.calls == 1 else {"name": "ok"}


async def test_usage_on_retry_and_callback_preserved():
    metrics = Metrics()
    token = current_metrics.set(metrics)
    seen = []
    try:
        result = await generate_structured(ReportedClient(), LLMRequest(
            "plan", "system", "user", Sample, max_tokens=100, usage_callback=seen.append
        ))
        assert result.name == "ok"
    finally:
        current_metrics.reset(token)
    assert len(seen) == 2
    data = metrics.render().decode()
    assert 'director_llm_reported_tokens_total{kind="input",provider="openai"} 40.0' in data
    assert 'director_llm_requested_output_tokens_total{provider="openai"} 200.0' in data
    assert 'director_llm_call_duration_seconds_count{outcome="rejected",provider="openai",stage="plan"} 1.0' in data
    assert 'director_llm_call_duration_seconds_count{outcome="success",provider="openai",stage="plan"} 1.0' in data


@pytest.mark.parametrize(("path", "expected"), [
    ("/healthz", "/healthz"),
    ("/v1/plans", "/v1/plans"),
    ("/v1/plans/private-id", "/v1/plans/{plan_id}"),
    ("/v1/plans/private-id/recompile", "/v1/plans/{plan_id}/recompile"),
    ("/v1/plans/private-id/unknown", "other"),
    ("/v1/plans/private-id/recompile/extra", "other"),
    ("/v1/plans/", "other"),
    ("/unregistered/private-id", "other"),
])
def test_metric_route_uses_only_known_templates(path, expected):
    assert metric_route(path) == expected
