"""Reproducible local workflow with fake planning and synthetic media only."""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
from pathlib import Path
from time import monotonic

from director.container import build_container
from director.core.config import Settings
from director.core.errors import DomainError
from director.domain.models import IdeaRequest, PromptPlan, ShotPatch
from director.domain.projects import VideoProject
from director.media.assembly import AssemblyError, AudioMix, _run, assemble_preview
from director.media.provenance import compare_revision, record_inventory

TENANT = "offline_video_demo"
COLORS = ("red", "green", "blue")


def _write(path: Path, data: dict) -> None:
    with path.open("x", encoding="utf-8") as output:
        json.dump(data, output, indent=2, allow_nan=False)


async def _plans() -> tuple[PromptPlan, VideoProject, PromptPlan, VideoProject, dict, dict]:
    settings = Settings(
        _env_file=None, env="test", llm_provider="fake", storage_backend="memory",
        api_keys="", prompt_version="v2", quality_review="off", asset_inspection=False,
        admission_enabled=False, metrics_enabled=False, gateway_base_url=None, gateway_api_key=None,
        max_duration_seconds=120, default_duration_seconds=15, max_shots=12,
    )
    container = build_container(settings)
    try:
        source = await container.plans.create(TENANT, IdeaRequest(
            idea="A ceramic mug on a wooden table in soft window light.",
            duration_seconds=18, target_model="seedance-2.0",
            aspect_ratio="16:9", generate_audio=True,
        ))
        project = await container.projects.create(TENANT, source.id)
        child = await container.plans.revise_shot(
            TENANT, source.id, ShotPatch(shot_index=2, camera="Locked close-up at eye level"),
        )
        revised_project = await container.projects.create(TENANT, child.id)
        original_frames = await container.plans.keyframes(TENANT, source.id)
        revised_frames = await container.plans.keyframes(TENANT, child.id)
        return (
            source, project, child, revised_project,
            original_frames.model_dump(mode="json"), revised_frames.model_dump(mode="json"),
        )
    finally:
        await container.aclose()


def _clip(path: Path, color: str, duration: int, frequency: int) -> None:
    _run([
        "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi",
        "-i", f"color=c={color}:s=320x180:r=24:d={duration}",
        "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000:duration={duration}",
        "-map", "0:v:0", "-map", "1:a:0", "-t", str(duration),
        "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
    ], monotonic() + 30)


def _tone(path: Path, frequency: int, duration: int) -> None:
    _run([
        "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi",
        "-i", f"sine=frequency={frequency}:sample_rate=48000:duration={duration}",
        "-c:a", "pcm_s16le", str(path),
    ], monotonic() + 30)


def run(output_dir: Path) -> dict:
    """Create a fresh local demo bundle. Never use customer files or real providers."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise AssemblyError("FFmpeg and ffprobe are required.")
    # Exclusive directory creation prevents overwriting previous demo files.
    output_dir.mkdir(mode=0o700, exist_ok=False)
    source, project, child, revised_project, frames, revised_frames = asyncio.run(_plans())
    if len(project.shots) != 3 or len(revised_project.shots) != 3:
        raise AssemblyError("Unexpected synthetic demo timeline.")
    for name, data in (
        ("source-plan.json", source.model_dump(mode="json")),
        ("source-project.json", project.model_dump(mode="json")),
        ("source-keyframes.json", frames),
        ("revised-plan.json", child.model_dump(mode="json")),
        ("revised-project.json", revised_project.model_dump(mode="json")),
        ("revised-keyframes.json", revised_frames),
    ):
        _write(output_dir / name, data)

    source_dir, revised_dir = output_dir / "source-clips", output_dir / "revised-clips"
    source_dir.mkdir(mode=0o700)
    revised_dir.mkdir(mode=0o700)
    for shot, color in zip(project.shots, COLORS, strict=True):
        _clip(source_dir / f"shot_{shot.shot_index:03d}.mp4", color,
              shot.duration_seconds, 330 + 110 * shot.shot_index)
    inventory = record_inventory(source, project, source_dir)
    _write(output_dir / "source-inventory.json", inventory.model_dump(mode="json"))
    comparison = compare_revision(source, project, child, revised_project, inventory, source_dir)
    _write(output_dir / "reuse-report.json", comparison)
    if [r["status"] for r in comparison["shots"]] != [
        "reuse_candidate", "replacement_required", "reuse_candidate",
    ]:
        raise AssemblyError("Unexpected synthetic reuse comparison.")
    # This explicit fixture-only copy is not a production authorization mechanism.
    for row, shot in zip(comparison["shots"], revised_project.shots, strict=True):
        name = f"shot_{shot.shot_index:03d}.mp4"
        if row["status"] == "reuse_candidate":
            shutil.copyfile(source_dir / name, revised_dir / name)
        else:
            _clip(revised_dir / name, "yellow", shot.duration_seconds, 880)
    revised_inventory = record_inventory(child, revised_project, revised_dir)
    _write(output_dir / "revised-inventory.json", revised_inventory.model_dump(mode="json"))
    for old, new in zip(inventory.clips, revised_inventory.clips, strict=True):
        if (old.clip_sha256 == new.clip_sha256) != (old.shot_index != 2):
            raise AssemblyError("Synthetic clip replacement verification failed.")

    music, voice = output_dir / "music-tone.wav", output_dir / "narration-tone.wav"
    _tone(music, 220, project.duration_seconds)
    _tone(voice, 1000, 6)
    mix = AudioMix(
        music=music, narration=voice, shot_gain=0.5, music_gain=0.25, narration_gain=0.8,
        music_fade_in=0.5, music_fade_out=0.5, duck_music=True,
    )
    original = assemble_preview(project, source_dir, output_dir / "source-preview.mp4",
                                preserve_audio=True, audio_mix=mix, timeout_s=120)
    revised = assemble_preview(revised_project, revised_dir, output_dir / "revised-preview.mp4",
                               preserve_audio=True, audio_mix=mix, timeout_s=120)
    report = {
        "mode": "offline_synthetic_video_demo", "llm_provider": source.meta.llm_provider,
        "shot_count": len(project.shots), "duration_seconds": project.duration_seconds,
        "revised_shot": 2, "synthetic_clips_copied": 2, "synthetic_clips_replaced": 1,
        "source_preview": original, "revised_preview": revised,
        "stored_jobs_still_blocked": all(
            s.job.status == "blocked" for p in (project, revised_project) for s in p.shots
        ),
        "live_dispatch": False, "ai_media_generated": False,
        "limitations": [
            "Fake LLM, solid-color clips and synthetic test tones; not a creative quality demonstration.",
            "Local fixture copying is not authenticated production reuse.",
        ],
    }
    _write(output_dir / "report.json", report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.output_dir), indent=2))
    except (AssemblyError, DomainError, ValueError, OSError):
        parser.exit(1, "Offline demo failed. Use a fresh directory and check local media tools.\n")


if __name__ == "__main__":
    main()
