import asyncio
import shutil
import subprocess

import pytest

from director.app import create_app
from director.domain.models import IdeaRequest, PromptPlan, ShotPatch
from director.media.assembly import AssemblyError
from director.media.provenance import ClipInventory, compare_revision, record_inventory, shot_fingerprints

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg and ffprobe required",
)


@pytest.fixture
async def revision(settings, tmp_path):
    c = create_app(settings.model_copy(update={"prompt_version": "v2"})).state.container
    source = await c.plans.create("acme", IdeaRequest(
        idea="A ceramic mug on a wooden table.", duration_seconds=18, target_model="seedance-2.0",
    ))
    child = await c.plans.revise_shot("acme", source.id, ShotPatch(shot_index=2, camera="Locked close-up"))
    project = await c.projects.create("acme", source.id)
    child_project = await c.projects.create("acme", child.id)
    for shot in project.shots:
        await asyncio.to_thread(subprocess.run, [
            "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
            f"color=red:s=160x120:r=24:d={shot.duration_seconds}",
            "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
            str(tmp_path / f"shot_{shot.shot_index:03d}.mp4"),
        ], check=True, timeout=30)
    inventory = await asyncio.to_thread(record_inventory, source, project, tmp_path)
    return source, project, child, child_project, inventory


async def test_revision_candidates_and_serialization(revision, tmp_path):
    source, project, child, child_project, inventory = revision
    source = PromptPlan.model_validate_json(source.model_dump_json())
    child = PromptPlan.model_validate_json(child.model_dump_json())
    inventory = ClipInventory.model_validate_json(inventory.model_dump_json())
    result = compare_revision(source, project, child, child_project, inventory, tmp_path)
    assert result["reuse_candidates"] == 2
    assert result["replacement_required"] == 1
    assert [r["reason"] for r in result["shots"]] == [
        "matching_local_bytes", "targeted_revision", "matching_local_bytes",
    ]
    assert not result["automatic_reuse"] and not result["live_dispatch"]
    assert all(r["continuity_review_required"] for r in result["shots"])


async def test_modified_or_missing_clip_not_reused(revision, tmp_path):
    source, project, child, child_project, inventory = revision
    first = tmp_path / "shot_001.mp4"
    data = first.read_bytes()
    first.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    (tmp_path / "shot_003.mp4").unlink()
    result = compare_revision(source, project, child, child_project, inventory, tmp_path)
    assert result["reuse_candidates"] == 0
    assert [r["reason"] for r in result["shots"]] == [
        "clip_unverified", "targeted_revision", "clip_unverified",
    ]


async def test_wrong_project_and_forged_record_rejected(revision, tmp_path):
    source, project, child, child_project, inventory = revision
    with pytest.raises(AssemblyError, match="Project does not match"):
        compare_revision(source, child_project, child, child_project, inventory, tmp_path)
    inventory.clips[0].input_sha256 = "0" * 64
    with pytest.raises(AssemblyError, match="provenance"):
        compare_revision(source, project, child, child_project, inventory, tmp_path)


async def test_changed_global_inputs_invalidate_all_candidates(revision, tmp_path):
    source, project, child, child_project, inventory = revision
    child.request.idea = "Different creative intent."
    result = compare_revision(source, project, child, child_project, inventory, tmp_path)
    assert result["reuse_candidates"] == 0
    assert result["shots"][0]["reason"] == "recorded_inputs_changed"
    assert shot_fingerprints(source)[1] != shot_fingerprints(child)[1]


async def test_unrelated_revision_and_symlink_rejected(revision, tmp_path):
    source, project, child, child_project, inventory = revision
    child.meta.revised_from = "unrelated"
    with pytest.raises(AssemblyError, match="direct targeted revision"):
        compare_revision(source, project, child, child_project, inventory, tmp_path)
    first = tmp_path / "shot_001.mp4"
    first.unlink()
    first.symlink_to(tmp_path / "shot_003.mp4")
    with pytest.raises(AssemblyError, match="non-symlink"):
        record_inventory(source, project, tmp_path)
