"""One operator CLI for idea-to-video evaluation; never a customer execution API."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Literal

from director.container import build_container
from director.core.config import Settings
from director.core.errors import DomainError, PlanInvalid
from director.domain.models import IdeaRequest, PromptPlan
from director.domain.projects import VideoProject
from director.evaluation import muapi_batch as batch
from director.evaluation import muapi_download as artifacts
from director.evaluation.muapi_pilot import _job, _read, _write, submit
from director.integrations.gateway import MuapiPilotClient
from director.media.assembly import PROFILES, AssemblyError

TENANT = "operator_evaluation"
Kind = Literal["image", "video"]


def _planning_settings(settings: Settings, *, allow_live_llm: bool,
                       max_submissions: int, mode: batch.Mode) -> Settings:
    if settings.env not in ("local", "test"):
        raise PlanInvalid("Evaluation CLI is restricted to local/test environments.")
    if settings.llm_provider != "fake" and not allow_live_llm:
        raise PlanInvalid("Live LLM planning requires explicit --allow-live-llm.")
    per_shot = 2 if mode == "keyframes" else 1
    cap = min(settings.max_shots, max_submissions // per_shot)
    if cap < 1:
        raise PlanInvalid("Submission allowance cannot cover even one shot.")
    # Revalidate the isolated settings. Never connect to an application database.
    data = settings.model_dump()
    data.update(
        storage_backend="memory", database_url=None, prompt_version="v2",
        asset_inspection=False, admission_enabled=False, metrics_enabled=False,
        llm_max_retries=0, max_shots=cap,
    )
    return Settings.model_validate(data)


async def _plan(settings: Settings, request: IdeaRequest) -> tuple[PromptPlan, VideoProject]:
    container = build_container(settings)
    try:
        await container.start()
        plan = await container.plans.create(TENANT, request)
        project = await container.projects.create(TENANT, plan.id)
        return plan, project
    finally:
        await container.aclose()


def start(root: Path, request: IdeaRequest, settings: Settings, *,
          mode: batch.Mode, max_submissions: int, allow_live_llm: bool = False) -> dict:
    request = IdeaRequest.model_validate(request.model_dump(mode="json"))
    if (mode not in ("text", "keyframes") or not 1 <= max_submissions <= 120
            or request.assets or request.target_model != "seedance-2.5"
            or request.duration_seconds is None or request.duration_seconds < 4
            or request.aspect_ratio is None or request.aspect_ratio.value not in PROFILES
            or request.resolution not in ("480p", "720p", "1080p") or not request.generate_audio):
        raise PlanInvalid("Use an asset-free Seedance 2.5 request with explicit supported video settings.")
    isolated = _planning_settings(settings, allow_live_llm=allow_live_llm,
                                  max_submissions=max_submissions, mode=mode)
    if request.duration_seconds > min(isolated.max_duration_seconds, isolated.max_shots * 15):
        raise PlanInvalid("Requested duration exceeds the allowed shot capacity.")
    root.mkdir(mode=0o700, exist_ok=False)
    # Record the attempt before any LLM request; a failed start never reruns in place.
    _write(root / "start.json", {
        "request": request.model_dump(mode="json"), "mode": mode,
        "max_submissions": max_submissions, "llm_provider": isolated.llm_provider,
        "llm_model": isolated.llm_model, "max_llm_calls": isolated.plan_max_llm_calls,
        "max_requested_output_tokens": isolated.plan_max_output_tokens,
        "llm_sdk_retries": 0,
    })
    plan, project = asyncio.run(_plan(isolated, request))
    batch.initialize(root / "batch", plan, project, mode=mode, max_submissions=max_submissions)
    return progress(root)


def _batch(root: Path) -> Path:
    if root.is_symlink() or not root.is_dir():
        raise PlanInvalid("Expected a private evaluation workspace.")
    directory = root / "batch"
    if directory.is_symlink() or not directory.is_dir():
        raise PlanInvalid("Evaluation workspace is incomplete.")
    return directory


def progress(root: Path) -> dict:
    directory = _batch(root)
    report = batch.status(directory)
    rows = report["rows"]
    states = {row["state"] for row in rows}
    final, assembly = directory / "final.mp4", directory / "assembly-report.json"
    if final.is_symlink() or assembly.is_symlink():
        raise PlanInvalid("Unexpected export symlink.")
    if final.exists() != assembly.exists():
        raise PlanInvalid("Incomplete export; inspect the workspace manually.")
    if final.exists() and not final.is_file():
        raise PlanInvalid("Unexpected export path.")
    if states & {"unknown_submission", "failed"}:
        next_action = "reconcile_in_provider_console"
    elif "prepared" in states:
        next_action = "review_and_submit_each_prepared_job"
    elif "submitted" in states:
        next_action = "poll"
    elif "not_prepared" in states:
        next_action = "review_opening_images_then_prepare_videos"
    elif report["all_videos_completed"]:
        if final.exists():
            next_action = "review_final_video"
        elif all((directory / "download-receipts" / f"shot_{row['shot_index']:03d}.json").is_file()
                 for row in rows if row["kind"] == "video"):
            next_action = "review_clips_then_export"
        else:
            next_action = "download"
    else:
        raise PlanInvalid("Unexpected evaluation state.")
    plan = PromptPlan.model_validate(_read(directory / "plan.json"))
    return report | {"llm_provider": plan.meta.llm_provider, "next_action": next_action,
                     "final_video": "batch/final.mp4" if final.exists() else None}


def _selected(root: Path, shot: int, kind: Kind) -> tuple[Path, dict]:
    rows = progress(root)["rows"]
    matches = [row for row in rows if row["shot_index"] == shot and row["kind"] == kind]
    if len(matches) != 1:
        raise PlanInvalid("Unknown evaluation job.")
    row = matches[0]
    if row["state"] != "prepared":
        raise PlanInvalid("Only a prepared, unclaimed job may be reviewed or submitted.")
    return _batch(root) / row["directory"], row


def review(root: Path, shot: int, kind: Kind) -> dict:
    path, row = _selected(root, shot, kind)
    job = _job(path)
    return {"job_sha256": row["job_sha256"], "endpoint": job.endpoint, "payload": job.payload(),
            "warning": "Private terminal only; payload may contain a signed image URL."}


def submit_selected(root: Path, shot: int, kind: Kind, *, approved_digest: str,
                    api_key: str, client_factory=MuapiPilotClient) -> dict:
    if progress(root)["next_action"] == "reconcile_in_provider_console":
        raise PlanInvalid("Resolve uncertain or failed jobs before further paid submissions.")
    path, row = _selected(root, shot, kind)
    if approved_digest != row["job_sha256"]:
        raise PlanInvalid("Approval must match the selected job digest.")
    submit(path, client_factory(api_key=api_key), approved_digest=approved_digest)
    return progress(root)


def prepare_conditioned(root: Path, *, reviewed: bool) -> dict:
    if not reviewed:
        raise PlanInvalid("Explicit opening-image review is required.")
    batch.prepare_videos(_batch(root))
    return progress(root)


def download(root: Path, *, allowed_hosts: list[str], transport=None) -> dict:
    directory = _batch(root)
    manifest = batch.collect(directory)
    path = directory / "downloads.json"
    if path.exists() or path.is_symlink():
        if _read(path) != manifest:
            raise PlanInvalid("Existing download manifest differs from current results.")
    else:
        _write(path, manifest)
    artifacts.download_batch(directory, allowed_hosts=allowed_hosts, transport=transport)
    return progress(root)


def export(root: Path, *, reviewed: bool, preserve_audio: bool = True) -> dict:
    artifacts.export_batch(_batch(root), reviewed=reviewed, preserve_audio=preserve_audio)
    return progress(root)


def _key(settings: Settings) -> str:
    if settings.muapi_api_key is None:
        raise PlanInvalid("Configure DIRECTOR_MUAPI_API_KEY in the environment or local .env.")
    return settings.muapi_api_key.get_secret_value()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "status", "review", "submit", "poll", "prepare-videos", "download", "export"):
        command = sub.add_parser(name)
        command.add_argument("--run-dir", type=Path, required=True)
        if name == "start":
            command.add_argument("--idea", required=True)
            command.add_argument("--duration", type=int, required=True)
            command.add_argument("--aspect-ratio", choices=tuple(PROFILES), default="16:9")
            command.add_argument("--resolution", choices=("480p", "720p", "1080p"), default="480p")
            command.add_argument("--mode", choices=("text", "keyframes"), default="text")
            command.add_argument("--max-submissions", type=int, required=True)
            command.add_argument("--allow-live-llm", action="store_true")
        if name in ("review", "submit"):
            command.add_argument("--shot", type=int, required=True)
            command.add_argument("--kind", choices=("image", "video"), required=True)
        if name == "submit":
            command.add_argument("--approve-job-sha256", required=True)
        if name == "prepare-videos":
            command.add_argument("--attest-reviewed-images", action="store_true")
        if name == "export":
            command.add_argument("--attest-reviewed-clips", action="store_true")
            command.add_argument("--silent", action="store_true")
    args = parser.parse_args()
    root = args.run_dir
    try:
        if args.command == "start":
            result = start(root, IdeaRequest(
                idea=args.idea, duration_seconds=args.duration, aspect_ratio=args.aspect_ratio,
                resolution=args.resolution, target_model="seedance-2.5",
            ), Settings(), mode=args.mode, max_submissions=args.max_submissions,
                allow_live_llm=args.allow_live_llm)
        elif args.command == "review":
            result = review(root, args.shot, args.kind)
        elif args.command == "submit":
            result = submit_selected(root, args.shot, args.kind, approved_digest=args.approve_job_sha256,
                                     api_key=_key(Settings()))
        elif args.command == "poll":
            batch.poll_submitted(_batch(root), api_key=_key(Settings()))
            result = progress(root)
        elif args.command == "prepare-videos":
            result = prepare_conditioned(root, reviewed=args.attest_reviewed_images)
        elif args.command == "download":
            result = download(root, allowed_hosts=Settings().artifact_allowed_hosts.split(","))
        elif args.command == "export":
            result = export(root, reviewed=args.attest_reviewed_clips, preserve_audio=not args.silent)
        else:
            result = progress(root)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (DomainError, AssemblyError, OSError, ValueError, KeyError):
        parser.exit(1, "Evaluation operation failed. Inspect the private workspace; never retry an uncertain submission.\n")


if __name__ == "__main__":
    main()
