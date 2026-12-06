import httpx
import pytest

from director.api.middleware import metric_route
from director.app import create_app
from director.core.errors import PlanInvalid
from director.domain.models import IdeaRequest, ShotPatch


async def source_plan(settings, *, assets=None):
    app = create_app(settings.model_copy(update={"prompt_version": "v2"}))
    c = app.state.container
    plan = await c.plans.create("acme", IdeaRequest(
        idea="A ceramic cup on a wooden table.", duration_seconds=18,
        target_model="seedance-2.0", assets=assets or [],
    ))
    return app, plan


async def test_revision_preserves_other_shots_and_is_idempotent(settings, headers):
    app, plan = await source_plan(settings)
    original = plan.model_dump(mode="json")
    path = f"/v1/plans/{plan.id}/revise-shot"
    request = {"shot_index": 2, "camera": "Locked medium close-up from eye level"}
    keyed = headers | {"Idempotency-Key": "revision-001"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(path, json=request, headers=keyed)
        assert response.status_code == 201, response.text
        child = response.json()
        assert child["id"] != plan.id
        assert child["params"] == original["params"]
        assert child["request"] == original["request"]
        assert child["prompts"][0] == original["prompts"][0]
        assert child["prompts"][2] == original["prompts"][2]
        assert child["prompts"][1]["prompt"] != original["prompts"][1]["prompt"]
        assert child["meta"]["revised_from"] == plan.id
        assert child["meta"]["revised_shot_index"] == 2
        assert child["meta"]["quality"]["status"] == "not_reassessed"
        assert child["meta"]["llm_execution"]["logical_calls"] == 0
        assert (await client.post(path, json=request, headers=keyed)).json() == child
        conflict = await client.post(path, json=request | {"camera": "Wide shot"}, headers=keyed)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "idempotency_conflict"
        assert (await client.get(f"/v1/plans/{plan.id}", headers=headers)).json() == original
        assert (await client.get(f"/v1/plans/{child['id']}", headers=headers)).json() == child
        keyframes = await client.get(f"/v1/plans/{child['id']}/keyframes", headers=headers)
        assert keyframes.status_code == 200
        assert keyframes.json()["shots"][1]["camera_context"] == request["camera"]


async def test_tenant_scope_and_strict_patch(settings, headers):
    app, plan = await source_plan(settings)
    path = f"/v1/plans/{plan.id}/revise-shot"
    request = {"shot_index": 1, "camera": "Locked shot"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(path, json=request, headers={"X-API-Key": "key-beta"})).status_code == 404
        assert (await client.post(path, json=request)).status_code == 401
        assert (await client.post(path, json=request | {"duration_seconds": 9}, headers=headers)).status_code == 422
        assert (await client.post(path, json={"shot_index": 1}, headers=headers)).status_code == 422
        assert (await client.post(path, json=request | {"shot_index": 99}, headers=headers)).status_code == 422


async def test_asset_tokens_cannot_be_removed_or_invented(settings):
    app, plan = await source_plan(settings, assets=[
        {"id": "cup", "role": "product", "url": "https://example.invalid/cup.png"},
    ])
    engine = app.state.container.plans._engine
    for description in ("A completely different product.", "A product with [[asset:cup]] [[asset:missing]]."):
        with pytest.raises(PlanInvalid, match="preserve existing asset tokens"):
            await engine.revise_shot(plan, ShotPatch(shot_index=1, description=description))
    child = await engine.revise_shot(plan, ShotPatch(
        shot_index=1, description="The [[asset:cup]] stands on a matte wooden counter.",
    ))
    before, after = plan.treatment.all_shots[0], child.treatment.all_shots[0]
    assert after.bindings == before.bindings
    assert after.asset_ids == before.asset_ids
    assert after.duration_seconds == before.duration_seconds
    assert child.prompts[0].gateway_payload["images_list"] == plan.prompts[0].gateway_payload["images_list"]


async def test_noop_and_unrelated_compiler_drift_rejected(settings):
    app, plan = await source_plan(settings)
    engine = app.state.container.plans._engine
    with pytest.raises(PlanInvalid, match="must change"):
        await engine.revise_shot(plan, ShotPatch(shot_index=1, camera=plan.treatment.all_shots[0].camera))
    plan.prompts[2].prompt += " stale"
    with pytest.raises(PlanInvalid, match="another compiled shot"):
        await engine.revise_shot(plan, ShotPatch(shot_index=1, camera="Locked close-up"))


async def test_revision_without_llm_and_recompile_lineage(settings):
    app, plan = await source_plan(settings)
    c = app.state.container

    async def forbidden(*args, **kwargs):
        pytest.fail("Revision or recompile must not call an LLM")

    c.llm.complete_json = forbidden
    child = await c.plans.revise_shot("acme", plan.id, ShotPatch(shot_index=1, camera="Locked close-up"))
    project = await c.projects.create("acme", child.id)
    assert all(shot.job.status == "blocked" for shot in project.shots)
    recompiled = await c.plans.recompile("acme", child.id, "seedance-2.5")
    assert recompiled.meta.recompiled_from == child.id
    assert recompiled.meta.revised_from is None
    assert recompiled.meta.revised_shot_index is None


async def test_v1_revision_rejected(client, headers, idea):
    plan = (await client.post("/v1/plans", json=idea, headers=headers)).json()
    response = await client.post(
        f"/v1/plans/{plan['id']}/revise-shot", json={"shot_index": 1, "camera": "Locked shot"}, headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "plan_invalid"


def test_revision_metric_route():
    assert metric_route("/v1/plans/private-id/revise-shot") == "/v1/plans/{plan_id}/revise-shot"
    assert metric_route("/v1/plans/private-id/revise-shot/other") == "other"
