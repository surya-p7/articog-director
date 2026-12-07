"""Resumable, operator-approved multi-shot MuAPI evaluation workspace."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Literal

from pydantic import Field

from director.core.errors import DomainError, PlanInvalid
from director.domain.models import PromptPlan, StrictBase
from director.domain.projects import VideoProject
from director.evaluation.muapi_pilot import (
    PilotJob,
    _digest,
    _https,
    _job,
    _read,
    _receipt,
    _write,
    poll,
    prepare,
    prepare_job,
)
from director.integrations.gateway import MuapiPilotClient
from director.media.assembly import PROFILES, AssemblyError, assemble_preview
from director.media.provenance import _validate_plan_project, record_inventory

Mode = Literal["text", "keyframes"]


class BatchSpec(StrictBase):
    version: Literal[1] = 1
    mode: Mode
    plan_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    project_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    max_submissions: int = Field(ge=1, le=120)


def _path(root: Path, index: int, kind: str) -> Path:
    return root / f"shot_{index:03d}_{kind}"


def _validate(plan: PromptPlan, project: VideoProject, mode: Mode, cap: int) -> None:
    _validate_plan_project(plan, project)
    if plan.params.aspect_ratio.value not in PROFILES:
        raise PlanInvalid("Batch preview supports 16:9, 9:16 or 1:1.")
    count = len(project.shots) * (2 if mode == "keyframes" else 1)
    if not count <= cap <= 120:
        raise PlanInvalid("Batch exceeds explicit submission allowance.")
    # Validate every video before preparing any paid image work.
    for shot in project.shots:
        prepare_job(plan, shot.shot_index, "video")
        if mode == "keyframes":
            prepare_job(plan, shot.shot_index, "image")


def initialize(root: Path, plan: PromptPlan, project: VideoProject, *,
               mode: Mode, max_submissions: int) -> dict:
    if mode not in ("text", "keyframes"):
        raise PlanInvalid("Unknown batch mode.")
    _validate(plan, project, mode, max_submissions)
    root.mkdir(mode=0o700, exist_ok=False)
    _write(root / "plan.json", plan.model_dump(mode="json"))
    _write(root / "project.json", project.model_dump(mode="json"))
    (root / "clips").mkdir(mode=0o700)
    for shot in project.shots:
        index = shot.shot_index
        kind = "image" if mode == "keyframes" else "video"
        prepare(_path(root, index, kind), prepare_job(plan, index, kind))
    spec = BatchSpec(
        mode=mode, max_submissions=max_submissions,
        plan_sha256=_digest(plan.model_dump(mode="json")),
        project_sha256=_digest(project.model_dump(mode="json")),
    )
    # A partially initialized workspace has no valid manifest and cannot advance.
    _write(root / "batch.json", spec.model_dump(mode="json"))
    return status(root)


def _load(root: Path) -> tuple[BatchSpec, PromptPlan, VideoProject]:
    if root.is_symlink() or not root.is_dir():
        raise PlanInvalid("Expected a private batch directory.")
    spec = BatchSpec.model_validate(_read(root / "batch.json"))
    plan = PromptPlan.model_validate(_read(root / "plan.json"))
    project = VideoProject.model_validate(_read(root / "project.json"))
    if (spec.plan_sha256 != _digest(plan.model_dump(mode="json"))
            or spec.project_sha256 != _digest(project.model_dump(mode="json"))):
        raise PlanInvalid("Batch source changed.")
    _validate(plan, project, spec.mode, spec.max_submissions)
    return spec, plan, project


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _state(root: Path, expected: PilotJob) -> dict:
    if _job(root) != expected:
        raise PlanInvalid("Prepared job does not match the batch plan.")
    claim, receipt, result = (root / name for name in ("claim.json", "receipt.json", "result.json"))
    row = {"job_sha256": expected.fingerprint(), "state": "prepared", "request_id": None}
    if not _exists(claim):
        if _exists(receipt) or _exists(result):
            raise PlanInvalid("Pilot journal is inconsistent.")
        return row
    if _read(claim).get("job_sha256") != expected.fingerprint():
        raise PlanInvalid("Pilot claim does not match the job.")
    if not _exists(receipt):
        if _exists(result):
            raise PlanInvalid("Pilot journal is inconsistent.")
        return row | {"state": "unknown_submission"}
    remote = _receipt(root, expected)
    row.update(state="submitted", request_id=remote)
    if _exists(result):
        value = _read(result)
        if (value.get("job_sha256") != expected.fingerprint() or value.get("request_id") != remote
                or value.get("status") not in ("completed", "failed")):
            raise PlanInvalid("Stored pilot result is inconsistent.")
        if value["status"] == "completed":
            if not isinstance(value.get("url"), str):
                raise PlanInvalid("Completed pilot result has no URL.")
            _https(value["url"])
        row["state"] = value["status"]
    return row


def _rows(root: Path, spec: BatchSpec, plan: PromptPlan, project: VideoProject) -> list[dict]:
    rows = []
    for shot in project.shots:
        index = shot.shot_index
        image_root = _path(root, index, "image")
        video_root = _path(root, index, "video")
        image_ready = True
        if spec.mode == "keyframes":
            image = _state(image_root, prepare_job(plan, index, "image"))
            rows.append({"shot_index": index, "kind": "image", "directory": image_root.name} | image)
            image_ready = image["state"] == "completed"
        if spec.mode == "keyframes" and not _exists(video_root):
            rows.append({"shot_index": index, "kind": "video", "directory": video_root.name,
                         "state": "not_prepared", "job_sha256": None, "request_id": None})
            continue
        if not image_ready:
            raise PlanInvalid("Video was prepared before its image completed.")
        job = prepare_job(plan, index, "image-to-video" if spec.mode == "keyframes" else "video",
                          image_root=image_root if spec.mode == "keyframes" else None)
        rows.append({"shot_index": index, "kind": "video", "directory": video_root.name}
                    | _state(video_root, job))
    receipts = [r["request_id"] for r in rows if r["request_id"] is not None]
    if len(set(receipts)) != len(receipts):
        raise PlanInvalid("Duplicate remote receipts in the batch.")
    return rows


def status(root: Path) -> dict:
    spec, plan, project = _load(root)
    rows = _rows(root, spec, plan, project)
    return {
        "mode": "operator_muapi_batch", "generation_mode": spec.mode,
        "plan_id": plan.id, "project_id": project.id, "duration_seconds": project.duration_seconds,
        "max_submissions": spec.max_submissions, "planned_submissions": len(rows),
        "claimed_submissions": sum(r["state"] not in ("prepared", "not_prepared") for r in rows),
        "all_videos_completed": all(r["state"] == "completed" for r in rows if r["kind"] == "video"),
        "rows": rows, "automatic_paid_submission": False,
    }


def prepare_videos(root: Path) -> dict:
    spec, plan, project = _load(root)
    rows = _rows(root, spec, plan, project)
    if spec.mode != "keyframes":
        raise PlanInvalid("Text-mode videos are already prepared.")
    if any(r["state"] != "completed" for r in rows if r["kind"] == "image"):
        raise PlanInvalid("Complete and review all opening images first.")
    jobs = [(r["shot_index"], prepare_job(
        plan, r["shot_index"], "image-to-video", image_root=_path(root, r["shot_index"], "image"),
    )) for r in rows if r["kind"] == "video" and r["state"] == "not_prepared"]
    for index, job in jobs:
        prepare(_path(root, index, "video"), job)
    return status(root)


def poll_submitted(root: Path, *, api_key: str, client_factory=MuapiPilotClient) -> dict:
    # GET only, one read for each currently submitted job. Never re-submit.
    for row in status(root)["rows"]:
        if row["state"] == "submitted":
            poll(root / row["directory"], client_factory(api_key=api_key))
    return status(root)


def collect(root: Path) -> dict:
    spec, plan, project = _load(root)
    rows = _rows(root, spec, plan, project)
    videos = [r for r in rows if r["kind"] == "video"]
    if any(r["state"] != "completed" for r in videos):
        raise PlanInvalid("All video results must complete before collection.")
    return {
        "plan_id": plan.id, "project_id": project.id, "plan_sha256": spec.plan_sha256,
        "artifact_origin": "operator_reviewed_provider_urls",
        "clips": [
            {"shot_index": r["shot_index"], "job_sha256": r["job_sha256"],
             "request_id": r["request_id"], "url": _read(root / r["directory"] / "result.json")["url"],
             "duration_seconds": shot.duration_seconds, "filename": f"shot_{shot.shot_index:03d}.mp4"}
            for r, shot in zip(videos, project.shots, strict=True)
        ],
    }


def assemble(root: Path, *, attest_downloaded_clips: bool, preserve_audio: bool = True) -> dict:
    if not attest_downloaded_clips:
        raise PlanInvalid("Explicit local clip attestation is required.")
    _, plan, project = _load(root)
    manifest = collect(root)
    if _read(root / "downloads.json") != manifest:
        raise PlanInvalid("Download manifest differs from completed video results.")
    if any(_exists(root / name) for name in ("final.mp4", "assembly-report.json")):
        raise PlanInvalid("Assembly output already exists.")
    inventory = record_inventory(plan, project, root / "clips")
    result = assemble_preview(
        project, root / "clips", root / "final.mp4",
        aspect_ratio=plan.params.aspect_ratio.value, preserve_audio=preserve_audio,
    )
    report = result | {
        "download_manifest_sha256": _digest(manifest),
        "inventory": inventory.model_dump(mode="json"),
        "artifact_origin_verified_by_director": False,
    }
    _write(root / "assembly-report.json", report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "status", "prepare-videos", "poll", "collect", "assemble"):
        command = sub.add_parser(name)
        command.add_argument("--batch-dir", required=True, type=Path)
        if name == "init":
            command.add_argument("--plan", required=True, type=Path)
            command.add_argument("--project", required=True, type=Path)
            command.add_argument("--mode", choices=("text", "keyframes"), default="text")
            command.add_argument("--max-submissions", required=True, type=int)
        if name == "assemble":
            command.add_argument("--attest-downloaded-clips", action="store_true")
            command.add_argument("--silent", action="store_true")
    args = parser.parse_args()
    root = args.batch_dir
    try:
        if args.command == "init":
            result = initialize(
                root, PromptPlan.model_validate(_read(args.plan)), VideoProject.model_validate(_read(args.project)),
                mode=args.mode, max_submissions=args.max_submissions,
            )
        elif args.command == "prepare-videos":
            result = prepare_videos(root)
        elif args.command == "poll":
            key = os.environ.get("DIRECTOR_MUAPI_API_KEY", "")
            if not key:
                raise PlanInvalid("Configure DIRECTOR_MUAPI_API_KEY.")
            result = poll_submitted(root, api_key=key)
        elif args.command == "collect":
            manifest = collect(root)
            _write(root / "downloads.json", manifest)
            result = {"manifest": "downloads.json", "clips": len(manifest["clips"])}
        elif args.command == "assemble":
            result = assemble(root, attest_downloaded_clips=args.attest_downloaded_clips,
                              preserve_audio=not args.silent)
        else:
            result = status(root)
        print(json.dumps(result, indent=2))
    except (AssemblyError, DomainError, ValueError, OSError, KeyError):
        parser.exit(1, "Batch operation failed; inspect the private workspace. Never retry an uncertain paid submission.\n")


if __name__ == "__main__":
    main()
