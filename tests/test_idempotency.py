import asyncio

import pytest

from director.core.errors import IdempotencyFailed, IdempotencyPending, PlanInvalid
from director.services.plans import PlanService


async def test_create_replay_and_conflict(client, headers, idea):
    keyed = headers | {"Idempotency-Key": "create-1"}
    first = await client.post("/v1/plans", json=idea, headers=keyed)
    second = await client.post("/v1/plans", json=idea, headers=keyed)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    changed = await client.post("/v1/plans", json=idea | {"idea": "Changed idea"}, headers=keyed)
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "idempotency_conflict"
    other = await client.post("/v1/plans", json=idea, headers=keyed | {"X-API-Key": "key-beta"})
    assert other.status_code == 201
    assert other.json()["id"] != first.json()["id"]


async def test_recompile_replay_and_operation_conflict(client, headers, idea):
    keyed = headers | {"Idempotency-Key": "create-2"}
    first = await client.post("/v1/plans", json=idea, headers=keyed)
    path = f"/v1/plans/{first.json()['id']}/recompile"
    body = {"target_model": "seedance-2.0"}
    conflict = await client.post(path, json=body, headers=keyed)
    assert conflict.status_code == 409
    keyed = headers | {"Idempotency-Key": "recompile-1"}
    a = await client.post(path, json=body, headers=keyed)
    b = await client.post(path, json=body, headers=keyed)
    assert a.status_code == b.status_code == 201
    assert a.json() == b.json()


async def test_invalid_key(client, headers, idea):
    result = await client.post("/v1/plans", json=idea, headers=headers | {"Idempotency-Key": "bad key"})
    assert result.status_code == 400
    assert result.json()["error"]["code"] == "invalid_idempotency_key"


async def test_unkeyed_requests_are_independent(client, headers, idea):
    a = await client.post("/v1/plans", json=idea, headers=headers)
    b = await client.post("/v1/plans", json=idea, headers=headers)
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]


async def test_concurrent_duplicate_and_replay(app, idea_model):
    service: PlanService = app.state.container.plans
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
    task = asyncio.create_task(service.create("tenant", idea_model, idempotency_key="same"))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        with pytest.raises(IdempotencyPending):
            await service.create("tenant", idea_model, idempotency_key="same")
    finally:
        release.set()
        first = await task
    assert await service.create("tenant", idea_model, idempotency_key="same") == first
    assert calls == 1


async def test_failed_request_does_not_repeat(app, idea_model):
    service: PlanService = app.state.container.plans
    calls = 0

    async def broken(request, *, tenant_id=None):
        nonlocal calls
        calls += 1
        raise PlanInvalid("test failure")

    service._engine.create_plan = broken
    with pytest.raises(PlanInvalid):
        await service.create("tenant", idea_model, idempotency_key="fail")
    with pytest.raises(IdempotencyFailed):
        await service.create("tenant", idea_model, idempotency_key="fail")
    assert calls == 1
