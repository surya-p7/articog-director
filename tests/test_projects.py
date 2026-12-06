import asyncio

import pytest

from director.api.middleware import metric_route
from director.core.errors import PlanInvalid
from director.services.projects import project_from_plan


async def test_create_replay_and_get_project(client, headers, idea):
    plan_response = await client.post("/v1/plans", json=idea, headers=headers)
    assert plan_response.status_code == 201
    plan = plan_response.json()
    body = {"plan_id": plan["id"]}
    a, b = await asyncio.gather(
        client.post("/v1/projects", json=body, headers=headers),
        client.post("/v1/projects", json=body, headers=headers),
    )
    assert a.status_code == b.status_code == 201
    project = a.json()
    assert project == b.json()
    assert project["status"] == "draft"
    assert project["plan_id"] == plan["id"]
    assert len(project["shots"]) == len(plan["prompts"])
    assert sum(s["duration_seconds"] for s in project["shots"]) == project["duration_seconds"]
    assert all(s["job"]["status"] == "blocked" and s["job"]["blocked_reason"] == "gateway_unverified"
               for s in project["shots"])
    assert len({s["job"]["id"] for s in project["shots"]}) == len(project["shots"])
    response = await client.get(f"/v1/projects/{project['id']}", headers=headers)
    assert response.status_code == 200
    assert response.json() == project
    assert (await client.get(f"/v1/projects/{project['id']}", headers={"X-API-Key": "key-beta"})).status_code == 404
    assert (await client.post("/v1/projects", json=body, headers={"X-API-Key": "key-beta"})).status_code == 404
    assert (await client.post("/v1/projects", json=body)).status_code == 401


async def test_missing_plan_and_strict_request(client, headers):
    assert (await client.post("/v1/projects", json={"plan_id": "unknown"}, headers=headers)).status_code == 404
    response = await client.post("/v1/projects", json={"plan_id": "unknown", "status": "queued"}, headers=headers)
    assert response.status_code == 422


async def test_inconsistent_plan_cannot_become_project(app, idea_model):
    plan = await app.state.container.plans.create("tenant", idea_model)
    plan.prompts.pop()
    with pytest.raises(PlanInvalid, match="exactly one"):
        project_from_plan(plan)


async def test_project_creation_does_not_call_llm(app, idea_model):
    c = app.state.container
    plan = await c.plans.create("tenant", idea_model)

    async def forbidden(*args, **kwargs):
        pytest.fail("Project creation must not call LLM")

    c.llm.complete_json = forbidden
    assert (await c.projects.create("tenant", plan.id)).status == "draft"


def test_project_route_labels_are_bounded():
    assert metric_route("/v1/projects") == "/v1/projects"
    assert metric_route("/v1/projects/private-id") == "/v1/projects/{project_id}"
    assert metric_route("/v1/projects/private-id/other") == "other"
