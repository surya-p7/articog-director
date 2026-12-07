import asyncio

import httpx
import pytest

from director.container import build_container
from director.core.config import Settings
from director.core.errors import GatewayOutcomeUnknown, PlanInvalid
from director.domain.models import IdeaRequest
from director.evaluation.muapi_batch import collect, initialize, poll_submitted, prepare_videos, status
from director.evaluation.muapi_pilot import _job, submit
from director.integrations.gateway import MuapiPilotClient


@pytest.fixture
def source():
    async def create():
        c = build_container(Settings(
            _env_file=None, env="test", llm_provider="fake", storage_backend="memory",
            api_keys="", prompt_version="v2", quality_review="off", asset_inspection=False,
            admission_enabled=False, metrics_enabled=False, gateway_base_url=None, gateway_api_key=None,
        ))
        try:
            plan = await c.plans.create("batch", IdeaRequest(
                idea="A ceramic mug on a wooden table.", duration_seconds=18, target_model="seedance-2.5",
                resolution="480p",
            ))
            return plan, await c.projects.create("batch", plan.id)
        finally:
            await c.aclose()
    return asyncio.run(create())


class Transport:
    def __init__(self):
        self.posts = 0
        self.gets = 0

    def handle(self, request):
        if request.method == "POST":
            self.posts += 1
            return httpx.Response(200, json={"request_id": f"job{self.posts}"})
        self.gets += 1
        remote = request.url.path.split("/")[-2]
        return httpx.Response(200, json={
            "request_id": remote, "status": "completed", "outputs": [f"https://example.invalid/{remote}"],
        })

    def client(self, *, api_key="test"):
        return MuapiPilotClient(api_key=api_key, transport=httpx.MockTransport(self.handle))


def approve(root, transport):
    for row in status(root)["rows"]:
        if row["state"] == "prepared":
            submit(root / row["directory"], transport.client(), approved_digest=row["job_sha256"])


def test_keyframe_batch_resumes_without_automatic_paid_calls(source, tmp_path):
    plan, project = source
    root = tmp_path / "batch"
    transport = Transport()
    report = initialize(root, plan, project, mode="keyframes", max_submissions=6)
    assert report["planned_submissions"] == 6
    assert report["claimed_submissions"] == 0
    assert transport.posts == 0
    with pytest.raises(PlanInvalid, match="opening images"):
        prepare_videos(root)
    approve(root, transport)
    assert transport.posts == 3
    poll_submitted(root, api_key="test", client_factory=transport.client)
    assert transport.gets == 3
    report = prepare_videos(root)
    assert report["claimed_submissions"] == 3
    assert prepare_videos(root) == report
    assert transport.posts == 3
    with pytest.raises(PlanInvalid, match="All video"):
        collect(root)
    for row in report["rows"]:
        if row["kind"] == "video":
            job = _job(root / row["directory"])
            assert job.image_url is not None and job.kind == "image-to-video"
    approve(root, transport)
    assert transport.posts == 6
    report = poll_submitted(root, api_key="test", client_factory=transport.client)
    assert report["all_videos_completed"] and report["claimed_submissions"] == 6
    assert transport.gets == 6
    assert poll_submitted(root, api_key="test", client_factory=transport.client) == report
    assert transport.gets == 6
    assert [c["filename"] for c in collect(root)["clips"]] == [
        "shot_001.mp4", "shot_002.mp4", "shot_003.mp4",
    ]


def test_cap_and_unknown_submission_fail_closed(source, tmp_path):
    plan, project = source
    root = tmp_path / "batch"
    with pytest.raises(PlanInvalid, match="allowance"):
        initialize(root, plan, project, mode="text", max_submissions=2)
    assert not root.exists()
    initialize(root, plan, project, mode="text", max_submissions=3)
    row = status(root)["rows"][0]

    def lost(request):
        raise httpx.ReadTimeout("unknown")

    with pytest.raises(GatewayOutcomeUnknown):
        submit(root / row["directory"], MuapiPilotClient(
            api_key="test", transport=httpx.MockTransport(lost),
        ), approved_digest=row["job_sha256"])
    report = status(root)
    assert report["rows"][0]["state"] == "unknown_submission"
    assert report["claimed_submissions"] == 1
    transport = Transport()
    assert poll_submitted(root, api_key="test", client_factory=transport.client) == report
    assert transport.posts == transport.gets == 0


def test_batch_rejects_tampered_job(source, tmp_path):
    plan, project = source
    root = tmp_path / "batch"
    initialize(root, plan, project, mode="text", max_submissions=3)
    path = root / "shot_001_video" / "job.json"
    job = _job(path.parent)
    job.prompt = "A completely different prompt"
    path.write_text(job.model_dump_json())
    with pytest.raises(PlanInvalid, match="does not match"):
        status(root)
