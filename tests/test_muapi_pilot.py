import asyncio

import httpx
import pytest

from director.container import build_container
from director.core.config import Settings
from director.core.errors import GatewayOutcomeUnknown, PlanInvalid
from director.domain.models import IdeaRequest
from director.evaluation.muapi_pilot import poll, prepare, prepare_job, submit
from director.integrations.gateway import MuapiPilotClient


@pytest.fixture
def plan():
    async def create():
        c = build_container(Settings(
            _env_file=None, env="test", llm_provider="fake", storage_backend="memory",
            api_keys="", prompt_version="v2", quality_review="off", asset_inspection=False,
            admission_enabled=False, metrics_enabled=False, gateway_base_url=None, gateway_api_key=None,
        ))
        try:
            return await c.plans.create("pilot", IdeaRequest(
                idea="A ceramic mug on a wooden table.", duration_seconds=6, target_model="seedance-2.5",
                resolution="480p",
            ))
        finally:
            await c.aclose()
    return asyncio.run(create())


def client(handler):
    return MuapiPilotClient(api_key="synthetic-key", transport=httpx.MockTransport(handler))


def test_live_pilot_documented_requests_and_image_to_video_chain(plan, tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.host == "api.muapi.ai"
        assert request.headers["x-api-key"] == "synthetic-key"
        assert "authorization" not in request.headers
        if request.method == "POST":
            return httpx.Response(200, json={"request_id": "receipt1"})
        return httpx.Response(200, json={
            "request_id": "receipt1", "status": "completed", "outputs": ["https://example.invalid/open.png"],
        })

    image = prepare_job(plan, 1, "image")
    root = tmp_path / "image"
    report = prepare(root, image)
    assert report["paid_submissions"] == 0 and not calls
    assert image.endpoint == "nano-banana"
    assert set(image.payload()) == {"prompt", "aspect_ratio"}
    assert "opening frame" in image.prompt
    submit(root, client(handler), approved_digest=image.fingerprint())
    result = poll(root, client(handler))
    assert result["status"] == "completed"
    video = prepare_job(plan, 1, "image-to-video", image_root=root)
    assert video.endpoint == "seedance-2.5-image-to-video"
    assert video.payload()["image_url"] == result["url"]
    assert video.payload()["prompt"] == plan.prompts[0].prompt
    assert "generate_audio" not in video.payload()
    assert calls[0].url.path == "/api/v1/nano-banana"
    assert calls[1].url.path == "/api/v1/predictions/receipt1/result"
    t2v = prepare_job(plan, 1, "video")
    assert t2v.endpoint == "seedance-2.5-text-to-video"
    assert t2v.payload()["duration"] == 6 and t2v.payload()["resolution"] == "480p"
    assert "image_url" not in t2v.payload()


def test_explicit_approval_and_unknown_submission_are_fail_closed(plan, tmp_path):
    job = prepare_job(plan, 1, "video")
    root = tmp_path / "video"
    prepare(root, job)
    calls = []

    def lost(request):
        calls.append(request)
        raise httpx.ReadTimeout("private provider detail")

    with pytest.raises(PlanInvalid, match="approval"):
        submit(root, client(lost), approved_digest="wrong")
    assert not calls and not (root / "claim.json").exists()
    with pytest.raises(GatewayOutcomeUnknown):
        submit(root, client(lost), approved_digest=job.fingerprint())
    assert (root / "claim.json").exists() and not (root / "receipt.json").exists()
    with pytest.raises(FileExistsError):
        submit(root, client(lost), approved_digest=job.fingerprint())
    assert len(calls) == 1


def test_result_must_contain_single_https_output(plan, tmp_path):
    job = prepare_job(plan, 1, "image")
    root = tmp_path / "image"
    prepare(root, job)
    submit(root, client(lambda req: httpx.Response(200, json={"request_id": "receipt1"})),
           approved_digest=job.fingerprint())
    for outputs in ([], ["http://example.invalid/x"], ["https://example.invalid/x", "https://example.invalid/y"]):
        with pytest.raises(PlanInvalid):
            poll(root, client(lambda req, outputs=outputs: httpx.Response(200, json={"status": "completed", "outputs": outputs})))
        assert not (root / "result.json").exists()
    assert poll(root, client(lambda req: httpx.Response(200, json={"status": "processing"})))["status"] == "pending_or_unrecognized"
    assert not (root / "result.json").exists()


def test_silent_video_and_inconsistent_payload_rejected(plan):
    plan.params.generate_audio = False
    plan.prompts[0].gateway_payload["generate_audio"] = False
    with pytest.raises(PlanInvalid, match="silent generation"):
        prepare_job(plan, 1, "video")
    plan.prompts[0].gateway_payload["duration"] = 99
    with pytest.raises(PlanInvalid, match="settings"):
        prepare_job(plan, 1, "video")
