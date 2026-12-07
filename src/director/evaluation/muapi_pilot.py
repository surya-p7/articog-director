"""Opt-in, one-shot live MuAPI evaluation; no customer job dispatch."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator

from director.core.errors import DomainError, PlanInvalid
from director.domain.models import PromptPlan, StrictBase
from director.engine.keyframes import build_keyframe_plan
from director.integrations.gateway import MuapiPilotClient

Kind = Literal["image", "video", "image-to-video"]
RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")
ENDPOINTS = {
    "image": "nano-banana", "video": "seedance-2.5-text-to-video",
    "image-to-video": "seedance-2.5-image-to-video",
}
MAX_JSON = 8 * 1024 * 1024
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,255}")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def _https(value: str) -> str:
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.fragment or len(value) > 4096 or any(c.isspace() for c in value)):
            raise ValueError
        # Validate port syntax as well. No artifact URLs are fetched by Director.
        _ = url.port
    except (ValueError, TypeError):
        raise PlanInvalid("Expected a bounded HTTPS artifact URL.") from None
    return value


class PilotJob(StrictBase):
    version: Literal[1] = 1
    plan_id: str = Field(min_length=1, max_length=80)
    plan_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    shot_index: int = Field(ge=1, le=60)
    kind: Kind
    prompt: str = Field(min_length=1, max_length=4000)
    aspect_ratio: str
    duration: int | None = Field(default=None, ge=4, le=15)
    resolution: Literal["480p", "720p", "1080p"] | None = None
    image_url: str | None = None

    @model_validator(mode="after")
    def _check(self) -> PilotJob:
        if self.aspect_ratio not in RATIOS or "[[asset:" in self.prompt:
            raise ValueError("Unsupported ratio or unresolved asset token")
        if self.kind == "image":
            if self.duration is not None or self.resolution is not None or self.image_url is not None:
                raise ValueError("Image jobs cannot contain video parameters")
        else:
            if self.duration is None or self.resolution is None:
                raise ValueError("Video jobs require explicit duration and resolution")
            if (self.kind == "image-to-video") != (self.image_url is not None):
                raise ValueError("Only image-to-video accepts an image")
            if self.image_url is not None:
                _https(self.image_url)
        return self

    @property
    def endpoint(self) -> str:
        return ENDPOINTS[self.kind]

    def payload(self) -> dict:
        result = {"prompt": self.prompt, "aspect_ratio": self.aspect_ratio}
        if self.kind != "image":
            result.update(duration=self.duration, resolution=self.resolution)
        if self.image_url is not None:
            result["image_url"] = self.image_url
        return result

    def fingerprint(self) -> str:
        return _digest(self.model_dump(mode="json"))


def _read(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise PlanInvalid("Expected a regular local JSON file.")
    with path.open("rb") as src:
        data = src.read(MAX_JSON + 1)
    if len(data) > MAX_JSON:
        raise PlanInvalid("Local JSON exceeds the size limit.")
    result = json.loads(data)
    if not isinstance(result, dict):
        raise PlanInvalid("Expected a JSON object.")
    return result


def _write(path: Path, value: dict) -> None:
    # Exclusive local operator journal. A crash/failed write is never a retry signal.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())


def _job(root: Path) -> PilotJob:
    if root.is_symlink() or not root.is_dir():
        raise PlanInvalid("Expected a private pilot directory.")
    return PilotJob.model_validate(_read(root / "job.json"))


def _receipt(root: Path, job: PilotJob) -> str:
    claim, receipt = _read(root / "claim.json"), _read(root / "receipt.json")
    if claim.get("job_sha256") != job.fingerprint() or receipt.get("job_sha256") != job.fingerprint():
        raise PlanInvalid("Pilot journal does not match the prepared job.")
    remote = receipt.get("request_id")
    if not isinstance(remote, str) or not ID.fullmatch(remote):
        raise PlanInvalid("Invalid recorded request ID.")
    return remote


def prepare_job(plan: PromptPlan, shot_index: int, kind: Kind, *,
                image_root: Path | None = None) -> PilotJob:
    if plan.request.assets:
        raise PlanInvalid("Initial live pilot supports asset-free V2 plans only.")
    if plan.params.target_model != "seedance-2.5":
        raise PlanInvalid("Initial live pilot requires a Seedance 2.5 plan.")
    frames = build_keyframe_plan(plan)
    if not 1 <= shot_index <= len(frames.shots):
        raise PlanInvalid("Unknown pilot shot.")
    shot = frames.shots[shot_index - 1]
    source_sha = _digest(plan.model_dump(mode="json"))
    fields = dict(plan_id=plan.id, plan_sha256=source_sha, shot_index=shot_index,
                  kind=kind, aspect_ratio=frames.aspect_ratio.value)
    if kind == "image":
        if image_root is not None:
            raise PlanInvalid("An image source is only accepted for image-to-video.")
        # Opening-frame prompt, not the full motion/audio/voiceover video prompt.
        parts = [
            "Create one still image of the opening frame. No motion sequence.",
            f"Opening moment: {shot.opening.moment or shot.description}",
            f"Subject: {plan.brief.subject}. Setting: {plan.brief.setting}",
            f"Visual style: {frames.visual_style}",
        ]
        if shot.composition is not None:
            parts.extend(f"{k.replace('_', ' ')}: {v}" for k, v in shot.composition.model_dump().items() if v)
        if shot.lighting:
            parts.append(f"Lighting: {shot.lighting}")
        if shot.opening.continuity_state:
            parts.append(f"Opening state: {shot.opening.continuity_state}")
        if frames.color_palette:
            parts.append("Palette: " + ", ".join(frames.color_palette))
        parts.extend(f"{c.name}: {c.description}" for c in shot.characters)
        parts.extend(c.instruction for c in frames.identity_constraints + shot.constraints if c.required)
        if frames.must_avoid:
            parts.append("Avoid: " + "; ".join(frames.must_avoid))
        return PilotJob(**fields, prompt="\n".join(parts))
    matches = [p for p in plan.prompts if p.shot_index == shot_index]
    if len(matches) != 1:
        raise PlanInvalid("Expected exactly one compiled prompt for the selected shot.")
    compiled = matches[0]
    expected = {
        "prompt": compiled.prompt, "aspect_ratio": frames.aspect_ratio.value,
        "duration": shot.end_seconds - shot.start_seconds, "resolution": plan.params.resolution,
        "generate_audio": plan.params.generate_audio,
    }
    if (compiled.model_id != "seedance-2.5" or compiled.mode != "text_to_video"
            or compiled.endpoint != ENDPOINTS["video"] or compiled.gateway_payload != expected
            or compiled.duration_seconds != expected["duration"]):
        raise PlanInvalid("Compiled video settings do not match the supported pilot contract.")
    # Public MuAPI schema does not consistently document a generate_audio field
    # for these routes. Do not silently override a request to disable audio.
    if not plan.params.generate_audio:
        raise PlanInvalid("Pilot cannot enforce silent generation; choose a plan allowing provider-default audio.")
    image_url = None
    if kind == "image-to-video":
        if image_root is None:
            raise PlanInvalid("Image-to-video requires a completed pilot image.")
        image_job = _job(image_root)
        result = _read(image_root / "result.json")
        if (image_job.kind != "image" or image_job.plan_sha256 != source_sha
                or image_job.plan_id != plan.id or image_job.shot_index != shot_index
                or result.get("job_sha256") != image_job.fingerprint()
                or result.get("request_id") != _receipt(image_root, image_job)
                or result.get("status") != "completed"):
            raise PlanInvalid("Opening image result does not match this plan and shot.")
        image_url = _https(result["url"])
    elif image_root is not None:
        raise PlanInvalid("An image source is only accepted for image-to-video.")
    return PilotJob(**fields, prompt=compiled.prompt, duration=compiled.duration_seconds,
                    resolution=plan.params.resolution, image_url=image_url)


def prepare(root: Path, job: PilotJob) -> dict:
    root.mkdir(mode=0o700, exist_ok=False)
    _write(root / "job.json", job.model_dump(mode="json"))
    return {"mode": "preflight", "job_sha256": job.fingerprint(), "endpoint": job.endpoint,
            "payload": job.payload(), "paid_submissions": 0,
            "audio": "provider_default" if job.kind != "image" else "not_applicable"}


async def _submit_remote(client: MuapiPilotClient, job: PilotJob) -> str:
    try:
        return await client.submit_pilot(job.endpoint, job.payload())
    finally:
        await client.aclose()


async def _poll_remote(client: MuapiPilotClient, remote: str) -> dict:
    try:
        return await client.result(remote)
    finally:
        await client.aclose()


def submit(root: Path, client: MuapiPilotClient, *, approved_digest: str) -> dict:
    job = _job(root)
    if approved_digest != job.fingerprint():
        raise PlanInvalid("Explicit approval must match the prepared job digest.")
    # Claim before the network call, with no overwrite. Never submit again from
    # this directory even if the response is lost or a process is interrupted.
    _write(root / "claim.json", {"job_sha256": job.fingerprint()})
    remote = asyncio.run(_submit_remote(client, job))
    receipt = {"job_sha256": job.fingerprint(), "request_id": remote}
    _write(root / "receipt.json", receipt)
    return receipt


def poll(root: Path, client: MuapiPilotClient) -> dict:
    job = _job(root)
    remote = _receipt(root, job)
    if (root / "result.json").exists():
        result = _read(root / "result.json")
        if result.get("job_sha256") != job.fingerprint() or result.get("request_id") != remote:
            raise PlanInvalid("Stored result does not match the job.")
        return result
    response = asyncio.run(_poll_remote(client, remote))
    if response.get("request_id") is not None and response["request_id"] != remote:
        raise PlanInvalid("MuAPI response request ID does not match the receipt.")
    status = response.get("status")
    result = {"job_sha256": job.fingerprint(), "request_id": remote}
    if status == "completed":
        outputs = response.get("outputs", response.get("output"))
        if not isinstance(outputs, list) or len(outputs) != 1 or not isinstance(outputs[0], str):
            raise PlanInvalid("Expected one documented output URL; inspect provider console.")
        result.update(status="completed", url=_https(outputs[0]))
    elif status == "failed":
        result["status"] = "failed"
    else:
        # Do not invent terminal states or return raw provider messages.
        return result | {"status": "pending_or_unrecognized"}
    _write(root / "result.json", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pre = sub.add_parser("prepare")
    pre.add_argument("--plan", type=Path, required=True)
    pre.add_argument("--shot", type=int, required=True)
    pre.add_argument("--kind", choices=tuple(ENDPOINTS), required=True)
    pre.add_argument("--image-job", type=Path)
    pre.add_argument("--job-dir", type=Path, required=True)
    send = sub.add_parser("submit")
    send.add_argument("--job-dir", type=Path, required=True)
    send.add_argument("--approve-job-sha256", required=True)
    check = sub.add_parser("poll")
    check.add_argument("--job-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            plan = PromptPlan.model_validate(_read(args.plan))
            result = prepare(args.job_dir, prepare_job(plan, args.shot, args.kind, image_root=args.image_job))
            print(json.dumps(result, indent=2))
            return
        key = os.environ.get("DIRECTOR_MUAPI_API_KEY", "")
        if not key:
            raise PlanInvalid("Configure DIRECTOR_MUAPI_API_KEY.")
        client = MuapiPilotClient(api_key=key)
        if args.command == "submit":
            result = submit(args.job_dir, client, approved_digest=args.approve_job_sha256)
        else:
            result = poll(args.job_dir, client)
        # Output URLs may be signed: keep them in private result.json, not stdout.
        print(json.dumps({k: v for k, v in result.items() if k != "url"}, indent=2))
    except (DomainError, OSError, ValueError, KeyError):
        parser.exit(1, "Pilot operation failed. Inspect the private job journal; never retry an uncertain submission.\n")


if __name__ == "__main__":
    main()
