import asyncio
import json
import shutil
import subprocess

import httpx
import pytest

from director.container import build_container
from director.core.config import Settings
from director.core.errors import GatewayOutcomeUnknown, PlanInvalid
from director.domain.models import IdeaRequest
from director.evaluation.muapi_batch import collect, initialize, poll_submitted, prepare_videos, status
from director.evaluation.muapi_download import download_batch, export_batch, verify_downloads
from director.evaluation.muapi_pilot import _job, _write, submit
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


def completed_batch(source, root):
    plan, project = source
    transport = Transport()
    initialize(root, plan, project, mode="text", max_submissions=3)
    approve(root, transport)
    poll_submitted(root, api_key="test", client_factory=transport.client)
    # Synthetic HTTPS host, no real DNS or HTTP.
    for row in status(root)["rows"]:
        path = root / row["directory"] / "result.json"
        result = json.loads(path.read_text())
        result["url"] = "https://cdn.example.com/" + row["request_id"]
        path.write_text(json.dumps(result))
    _write(root / "downloads.json", collect(root))


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_download_resume_and_export(source, tmp_path):
    root = tmp_path / "batch"
    completed_batch(source, root)
    fixture = tmp_path / "clip.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
        "color=red:s=160x120:r=24:d=6", "-c:v", "libx264", "-threads", "2",
        "-pix_fmt", "yuv420p", str(fixture),
    ], check=True, timeout=30)
    data = fixture.read_bytes()
    calls = []

    def get(request):
        assert request.method == "GET" and request.url.host == "cdn.example.com"
        assert "authorization" not in request.headers and "x-api-key" not in request.headers
        assert "cookie" not in request.headers
        calls.append(request.url.path)
        return httpx.Response(200, content=data, headers={"content-type": "video/mp4", "set-cookie": "x=y"})

    options = {"allowed_hosts": ["cdn.example.com"], "transport": httpx.MockTransport(get)}
    assert download_batch(root, **options)["new_downloads"] == 3
    assert download_batch(root, **options)["new_downloads"] == 0
    assert calls == ["/job1", "/job2", "/job3"]
    assert verify_downloads(root)["clips"] == 3
    with pytest.raises(PlanInvalid, match="attest"):
        export_batch(root, reviewed=False)
    report = export_batch(root, reviewed=True, preserve_audio=False)
    assert report["download_receipts_verified"] == 3
    assert report["duration_seconds"] == 18 and (root / "final.mp4").is_file()
    path = root / "clips" / "shot_001.mp4"
    path.write_bytes(data + b"changed")
    with pytest.raises(PlanInvalid, match="receipt"):
        verify_downloads(root)


def test_download_rejects_unapproved_hosts_and_redirects(source, tmp_path):
    root = tmp_path / "batch"
    completed_batch(source, root)
    calls = []

    def redirect(request):
        calls.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://untrusted.example.com/video.mp4"})

    transport = httpx.MockTransport(redirect)
    with pytest.raises(PlanInvalid, match="host policy"):
        download_batch(root, allowed_hosts=["other.example.com"], transport=transport)
    assert not calls
    with pytest.raises(PlanInvalid, match="HTTP status"):
        download_batch(root, allowed_hosts=["cdn.example.com"], transport=transport)
    assert calls == ["cdn.example.com"]
    assert not list((root / "clips").iterdir())


@pytest.mark.parametrize("headers, message", [
    ({"content-type": "text/html"}, "not an MP4"),
    ({"content-type": "video/mp4", "content-length": "999999999"}, "content length"),
    ({"content-type": "video/mp4", "content-encoding": "gzip"}, "Compressed"),
])
def test_download_rejects_invalid_response(source, tmp_path, headers, message):
    root = tmp_path / "batch"
    completed_batch(source, root)
    with pytest.raises(PlanInvalid, match=message):
        download_batch(root, allowed_hosts=["cdn.example.com"], transport=httpx.MockTransport(
            lambda req: httpx.Response(200, headers=headers, stream=httpx.ByteStream(b"bad")),
        ))
    assert not list((root / "clips").iterdir())
