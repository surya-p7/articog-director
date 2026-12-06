async def test_health(client):
    assert (await client.get("/healthz")).json() == {"status": "ok"}


async def test_auth_required(client, idea):
    r = await client.post("/v1/plans", json=idea)
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"
    r = await client.post("/v1/plans", json=idea, headers={"X-API-Key": "wrong"})
    assert r.status_code == 401


async def test_create_and_fetch_plan(client, headers, idea):
    r = await client.post("/v1/plans", json=idea, headers=headers)
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["prompts"] and plan["meta"]["llm_provider"] == "fake"
    assert r.headers["x-request-id"]
    got = await client.get(f"/v1/plans/{plan['id']}", headers=headers)
    assert got.status_code == 200 and got.json()["id"] == plan["id"]


async def test_tenants_cannot_read_each_others_plans(client, headers, idea):
    plan = (await client.post("/v1/plans", json=idea, headers=headers)).json()
    other = await client.get(f"/v1/plans/{plan['id']}", headers={"X-API-Key": "key-beta"})
    assert other.status_code == 404


async def test_recompile_endpoint(client, headers, idea):
    plan = (await client.post("/v1/plans", json=idea, headers=headers)).json()
    r = await client.post(
        f"/v1/plans/{plan['id']}/recompile", json={"target_model": "seedance-2.0"}, headers=headers
    )
    assert r.status_code == 201
    assert r.json()["meta"]["recompiled_from"] == plan["id"]


async def test_unknown_model_and_validation_errors_use_error_envelope(client, headers, idea):
    r = await client.post("/v1/plans", json={**idea, "target_model": "nope"}, headers=headers)
    assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_model"
    r = await client.post("/v1/plans", json={"idea": "x"}, headers=headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    r = await client.post("/v1/plans", json={**idea, "surprise": 1}, headers=headers)
    assert r.status_code == 422


async def test_models_listing(client, headers):
    r = await client.get("/v1/models", headers=headers)
    assert {m["id"] for m in r.json()} == {"seedance-2.5", "seedance-2.0"}


def test_production_requires_keys_and_real_llm():
    import pytest

    from director.core.config import Settings

    with pytest.raises(ValueError):
        Settings(_env_file=None, env="production", llm_provider="anthropic")
    with pytest.raises(ValueError):
        Settings(_env_file=None, env="production", api_keys="a:b", llm_provider="fake")
