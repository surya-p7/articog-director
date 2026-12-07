import shutil
import subprocess

import httpx
import pytest

from director.core.config import Settings
from director.core.errors import GatewayOutcomeUnknown, PlanInvalid
from director.domain.models import IdeaRequest
from director.evaluation.live_workflow import (
    download,
    export,
    prepare_conditioned,
    progress,
    review,
    start,
    submit_selected,
)
from director.evaluation.muapi_batch import poll_submitted
from director.integrations.gateway import MuapiPilotClient


def settings(**overrides):
    values = {
        "env": "test", "llm_provider": "fake", "storage_backend": "memory",
        "api_keys": "", "metrics_enabled": False, "admission_enabled": False,
        "asset_inspection": False, "quality_review": "off", "max_shots": 12,
    }
    return Settings(_env_file=None, **(values | overrides))


def request():
    return IdeaRequest(idea="A cinematic ceramic mug on a wooden table.",
                       duration_seconds=6, aspect_ratio="16:9", resolution="480p")


class Provider:
    def __init__(self):
        self.posts = 0
        self.gets = 0

    def handle(self, req):
        if req.method == "POST":
            self.posts += 1
            return httpx.Response(200, json={"request_id": f"job{self.posts}"})
        self.gets += 1
        remote = req.url.path.split("/")[-2]
        return httpx.Response(200, json={
            "status": "completed", "request_id": remote,
            "outputs": [f"https://cdn.example.com/{remote}"],
        })

    def client(self, *, api_key):
        return MuapiPilotClient(api_key=api_key, transport=httpx.MockTransport(self.handle))


def approve(root, kind, provider):
    prepared = review(root, 1, kind)
    return submit_selected(root, 1, kind, approved_digest=prepared["job_sha256"],
                           api_key="test", client_factory=provider.client)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_unified_workflow_from_idea_to_export(tmp_path):
    root = tmp_path / "run"
    provider = Provider()
    report = start(root, request(), settings(), mode="keyframes", max_submissions=2)
    assert report["llm_provider"] == "fake" and report["planned_submissions"] == 2
    assert report["next_action"] == "review_and_submit_each_prepared_job"
    assert provider.posts == 0
    with pytest.raises(PlanInvalid, match="Approval"):
        submit_selected(root, 1, "image", approved_digest="wrong",
                        api_key="test", client_factory=provider.client)
    assert provider.posts == 0
    assert approve(root, "image", provider)["next_action"] == "poll"
    poll_submitted(root / "batch", api_key="test", client_factory=provider.client)
    assert progress(root)["next_action"] == "review_opening_images_then_prepare_videos"
    with pytest.raises(PlanInvalid, match="review"):
        prepare_conditioned(root, reviewed=False)
    prepare_conditioned(root, reviewed=True)
    assert review(root, 1, "video")["payload"]["image_url"] == "https://cdn.example.com/job1"
    approve(root, "video", provider)
    poll_submitted(root / "batch", api_key="test", client_factory=provider.client)
    assert progress(root)["next_action"] == "download"
    fixture = tmp_path / "clip.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
        "color=red:s=160x120:r=24:d=6", "-c:v", "libx264", "-threads", "2",
        "-pix_fmt", "yuv420p", str(fixture),
    ], check=True, timeout=30)
    transport = httpx.MockTransport(lambda req: httpx.Response(
        200, content=fixture.read_bytes(), headers={"content-type": "video/mp4"},
    ))
    assert download(root, allowed_hosts=["cdn.example.com"], transport=transport)["next_action"] == "review_clips_then_export"
    with pytest.raises(PlanInvalid, match="attest"):
        export(root, reviewed=False)
    report = export(root, reviewed=True, preserve_audio=False)
    assert report["next_action"] == "review_final_video"
    assert (root / report["final_video"]).is_file()
    assert provider.posts == provider.gets == 2
    with pytest.raises(FileExistsError):
        start(root, request(), settings(), mode="keyframes", max_submissions=2)


def test_live_planning_and_submission_capacity_require_explicit_approval(tmp_path):
    root = tmp_path / "run"
    with pytest.raises(PlanInvalid, match="allow-live-llm"):
        start(root, request(), settings(llm_provider="openrouter"), mode="text", max_submissions=1)
    assert not root.exists()
    with pytest.raises(PlanInvalid, match="allowance"):
        start(root, request(), settings(), mode="keyframes", max_submissions=1)
    assert not root.exists()


def test_uncertain_submission_blocks_other_paid_jobs(tmp_path):
    root = tmp_path / "run"
    idea = request()
    idea.duration_seconds = 12
    start(root, idea, settings(), mode="text", max_submissions=2)

    def lost(req):
        raise httpx.ReadTimeout("uncertain")

    def factory(*, api_key):
        return MuapiPilotClient(api_key=api_key, transport=httpx.MockTransport(lost))

    with pytest.raises(GatewayOutcomeUnknown):
        submit_selected(root, 1, "video", approved_digest=review(root, 1, "video")["job_sha256"],
                        api_key="test", client_factory=factory)
    assert progress(root)["next_action"] == "reconcile_in_provider_console"
    provider = Provider()
    with pytest.raises(PlanInvalid, match="Resolve uncertain"):
        submit_selected(root, 2, "video", approved_digest=review(root, 2, "video")["job_sha256"],
                        api_key="test", client_factory=provider.client)
    assert provider.posts == 0
