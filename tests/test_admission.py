import asyncio

import pytest

from director.app import create_app
from director.core.errors import AdmissionRejected, PlanInvalid
from director.repositories.admission import AdmissionLimits
from director.repositories.memory import InMemoryPlanRepository


async def test_memory_rate_and_window_reset(monkeypatch):
    now = [60.0]
    monkeypatch.setattr("director.repositories.memory.monotonic", lambda: now[0])
    repo = InMemoryPlanRepository()
    limits = AdmissionLimits(1, 1, 2)
    token = await repo.admit("a", limits)
    await repo.release("a", token)
    with pytest.raises(AdmissionRejected) as caught:
        await repo.admit("a", limits)
    assert caught.value.details["reason"] == "tenant_rate_limit"
    other = await repo.admit("b", limits)
    await repo.release("b", other)
    now[0] = 120.0
    assert await repo.admit("a", limits)


async def test_memory_concurrency_and_scoped_release():
    repo = InMemoryPlanRepository()
    limits = AdmissionLimits(10, 1, 2)
    a = await repo.admit("a", limits)
    await repo.release("b", a)
    with pytest.raises(AdmissionRejected) as caught:
        await repo.admit("a", limits)
    assert caught.value.details["reason"] == "tenant_concurrency_limit"
    b = await repo.admit("b", limits)
    with pytest.raises(AdmissionRejected) as caught:
        await repo.admit("c", limits)
    assert caught.value.details["reason"] == "global_concurrency_limit"
    await repo.release("a", a)
    assert await repo.admit("c", limits)
    await repo.release("b", b)


async def test_rejected_key_can_retry_without_poisoning(settings, idea_model):
    app = create_app(settings.model_copy(update={"admission_enabled": True, "tenant_concurrency": 1}))
    service = app.state.container.plans
    original = service._engine.create_plan
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def blocked(request, *, tenant_id=None):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return await original(request, tenant_id=tenant_id)

    service._engine.create_plan = blocked
    task = asyncio.create_task(service.create("tenant", idea_model, idempotency_key="first"))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        with pytest.raises(AdmissionRejected):
            await service.create("tenant", idea_model, idempotency_key="second")
        assert calls == 1
    finally:
        release.set()
        await task
    await service.create("tenant", idea_model, idempotency_key="second")
    assert calls == 2


async def test_release_after_failure_and_cancellation(settings, idea_model):
    app = create_app(settings.model_copy(update={"admission_enabled": True, "tenant_concurrency": 1}))
    service = app.state.container.plans
    original = service._engine.create_plan

    async def broken(request, *, tenant_id=None):
        raise PlanInvalid("test failure")

    service._engine.create_plan = broken
    with pytest.raises(PlanInvalid):
        await service.create("tenant", idea_model)
    started = asyncio.Event()

    async def blocked(request, *, tenant_id=None):
        started.set()
        await asyncio.Event().wait()

    service._engine.create_plan = blocked
    task = asyncio.create_task(service.create("tenant", idea_model))
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    service._engine.create_plan = original
    assert await service.create("tenant", idea_model)


async def test_http_429_retry_after(settings, idea, headers):
    import httpx

    app = create_app(settings.model_copy(update={"admission_enabled": True, "tenant_requests_per_minute": 1}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/v1/plans", json=idea, headers=headers)).status_code == 201
        response = await client.post("/v1/plans", json=idea, headers=headers)
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "60"
        assert response.json()["error"]["details"]["reason"] == "tenant_rate_limit"
