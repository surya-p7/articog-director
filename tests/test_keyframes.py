import json

import httpx
import pytest

from director.api.middleware import metric_route
from director.app import create_app
from director.core.errors import PlanInvalid
from director.domain.models import AssetBinding, CharacterSpec, ContinuityState, IdeaRequest
from director.engine.keyframes import build_keyframe_plan


async def v2_plan(settings, *, assets=None, duration=18):
    app = create_app(settings.model_copy(update={"prompt_version": "v2"}))
    plan = await app.state.container.plans.create("acme", IdeaRequest(
        idea="A ceramic cup on a wooden table.", target_model="seedance-2.0",
        duration_seconds=duration, assets=assets or [],
    ))
    return app, plan


async def test_keyframe_endpoint_is_read_only_and_tenant_scoped(settings, headers):
    app, plan = await v2_plan(settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        path = f"/v1/plans/{plan.id}/keyframes"
        first = await client.get(path, headers=headers)
        assert first.status_code == 200
        data = first.json()
        assert not data["generation_enabled"]
        assert data["duration_seconds"] == 18
        assert len(data["shots"]) == len(plan.prompts) == 3
        assert data["shots"][0]["start_seconds"] == 0
        assert data["shots"][-1]["end_seconds"] == 18
        assert all(s["opening"]["source"] == "still_to_design" for s in data["shots"])
        assert len(data["boundaries"]) == 2
        assert all(not b["automatic_reuse"] for b in data["boundaries"])
        assert (await client.get(path, headers=headers)).json() == data
        assert (await client.get(path, headers={"X-API-Key": "key-beta"})).status_code == 404
        assert (await client.get(path)).status_code == 401
        assert await app.state.container.plans.get("acme", plan.id) == plan


async def test_supplied_frames_preserved_without_urls(settings):
    assets = [
        {"id": "first", "role": "first_frame", "url": "https://example.invalid/first.png?secret=one"},
        {"id": "last", "role": "last_frame", "url": "https://example.invalid/last.png?secret=two"},
    ]
    _, plan = await v2_plan(settings, assets=assets, duration=6)
    data = build_keyframe_plan(plan).model_dump(mode="json")
    shot = data["shots"][0]
    assert shot["opening"]["supplied_asset_id"] == "first"
    assert shot["ending"]["supplied_asset_id"] == "last"
    assert shot["opening"]["source"] == shot["ending"]["source"] == "supplied_image"
    assert "example.invalid" not in json.dumps(data)
    assert not data["boundaries"]


async def test_references_and_explicit_states_are_preserved(settings):
    _, plan = await v2_plan(settings, assets=[
        {"id": "cup", "role": "product", "url": "https://example.invalid/product.png",
         "description": "Matte teal ceramic"},
    ])
    shots = plan.treatment.all_shots
    shots[0].continuity = ContinuityState(outgoing_state="Cup is upright.")
    shots[1].continuity = ContinuityState(incoming_state="Cup is upright.")
    plan.treatment.characters = [CharacterSpec(name="Cup", description="Teal ceramic", asset_id="cup")]
    result = build_keyframe_plan(plan)
    assert result.shots[0].references[0].asset_id == "cup"
    assert result.shots[0].characters[0].asset_id == "cup"
    assert result.boundaries[0].status == "states_available"
    assert result.boundaries[0].outgoing_state == result.boundaries[0].incoming_state
    assert not result.boundaries[0].automatic_reuse
    assert result.boundaries[1].status == "state_missing"
    assert result.boundaries[1].scene_change


async def test_bad_binding_and_missing_timeline_rejected(settings):
    _, plan = await v2_plan(settings)
    shot = plan.treatment.all_shots[0]
    shot.bindings.append(AssetBinding(asset_id="missing", usage="reference"))
    with pytest.raises(PlanInvalid, match="supplied image"):
        build_keyframe_plan(plan)
    shot.bindings.clear()
    shot.duration_seconds += 1
    with pytest.raises(PlanInvalid, match="timeline"):
        build_keyframe_plan(plan)


async def test_v1_keyframes_rejected(client, idea, headers):
    plan = (await client.post("/v1/plans", json=idea, headers=headers)).json()
    response = await client.get(f"/v1/plans/{plan['id']}/keyframes", headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "plan_invalid"


def test_keyframe_route_is_bounded():
    assert metric_route("/v1/plans/private-id/keyframes") == "/v1/plans/{plan_id}/keyframes"
    assert metric_route("/v1/plans/private-id/keyframes/extra") == "other"
