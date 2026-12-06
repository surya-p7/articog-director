"""Operator-attested local clip inventory and conservative revision reuse candidates."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal

from pydantic import Field, model_validator

from director.core.errors import DomainError
from director.domain.models import PlanMetaV2, PromptPlan, StrictBase, TreatmentV2
from director.domain.projects import VideoProject
from director.media.assembly import (
    MAX_CLIP_BYTES,
    MAX_TOTAL_BYTES,
    TOLERANCE_SECONDS,
    AssemblyError,
    _duration,
    _probe,
)
from director.services.projects import project_from_plan

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
MAX_JSON_BYTES = 8 * 1024 * 1024


class ClipRecord(StrictBase):
    shot_index: int = Field(ge=1, le=60)
    job_id: str
    input_sha256: Digest
    clip_sha256: Digest
    byte_count: int = Field(ge=1, le=MAX_CLIP_BYTES)


class ClipInventory(StrictBase):
    version: Literal[1] = 1
    plan_id: str
    project_id: str
    plan_sha256: Digest
    clips: list[ClipRecord] = Field(min_length=1, max_length=60)
    provenance: Literal["operator_attested_local"] = "operator_attested_local"

    @model_validator(mode="after")
    def _ordered(self) -> ClipInventory:
        if [r.shot_index for r in self.clips] != list(range(1, len(self.clips) + 1)):
            raise ValueError("Inventory must cover contiguous ordered shots.")
        if len({r.job_id for r in self.clips}) != len(self.clips):
            raise ValueError("Inventory contains duplicate job IDs.")
        if sum(r.byte_count for r in self.clips) > MAX_TOTAL_BYTES:
            raise ValueError("Inventory exceeds total clip byte limit.")
        return self


def _digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _validate_plan_project(plan: PromptPlan, project: VideoProject) -> None:
    if not isinstance(plan.treatment, TreatmentV2) or not isinstance(plan.meta, PlanMetaV2):
        raise AssemblyError("Reuse comparison requires V2 plans.")
    if plan.meta.prompt_version != "v2":
        raise AssemblyError("Reuse comparison requires V2 plans.")
    project = VideoProject.model_validate(project.model_dump(mode="json"))
    expected = project_from_plan(plan)
    actual_rows = [(s.shot_index, s.scene_index, s.duration_seconds, s.model_id) for s in project.shots]
    expected_rows = [(s.shot_index, s.scene_index, s.duration_seconds, s.model_id) for s in expected.shots]
    if (project.plan_id != plan.id or project.duration_seconds != plan.params.duration_seconds
            or actual_rows != expected_rows):
        raise AssemblyError("Project does not match the saved plan timeline.")


def shot_fingerprints(plan: PromptPlan) -> dict[int, str]:
    """Compare recorded inputs, not mutable asset bytes or provider runtime identity."""
    if not isinstance(plan.meta, PlanMetaV2) or not isinstance(plan.treatment, TreatmentV2):
        raise AssemblyError("Reuse comparison requires V2 plans.")
    common = {
        "schema": 1,
        "request": plan.request.model_dump(mode="json"),
        "params": plan.params.model_dump(mode="json"),
        "brief": plan.brief.model_dump(mode="json"),
        "style": plan.treatment.style.model_dump(mode="json"),
        "characters": [c.model_dump(mode="json") for c in plan.treatment.characters],
        "logline": plan.treatment.logline,
        "planning_model": plan.meta.planning_model_id,
        "profile_version": plan.meta.model_profile_version,
        "playbook": plan.meta.creative_playbook,
        "asset_observations": [a.model_dump(mode="json") for a in plan.meta.asset_observations],
    }
    prompts = {p.shot_index: p for p in plan.prompts}
    return {
        shot.index: _digest({
            "global": common,
            "scene": {"index": scene.index, "title": scene.title, "purpose": scene.purpose},
            "shot": shot.model_dump(mode="json"),
            "compiled": prompts[shot.index].model_dump(mode="json"),
        })
        for scene in plan.treatment.scenes for shot in scene.shots
    }


def _root(clips_dir: Path) -> Path:
    if clips_dir.is_symlink() or not clips_dir.is_dir():
        raise AssemblyError("Use a trusted local clip directory.")
    return clips_dir.resolve()


def _hash_clip(path: Path, *, deadline: float, limit: int = MAX_CLIP_BYTES) -> tuple[str, int]:
    if path.is_symlink() or not path.is_file():
        raise AssemblyError("Clip is missing or is not a regular non-symlink file.")
    size = path.stat().st_size
    if not 0 < size <= limit:
        raise AssemblyError("Clip exceeds local byte limits.")
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        while chunk := source.read(1024 * 1024):
            if monotonic() >= deadline:
                raise AssemblyError("Clip inventory deadline exceeded.")
            total += len(chunk)
            if total > limit:
                raise AssemblyError("Clip exceeds local byte limits.")
            digest.update(chunk)
        after = os.fstat(source.fileno())
    if total != size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise AssemblyError("Clip changed while being inspected.")
    return digest.hexdigest(), total


def record_inventory(plan: PromptPlan, project: VideoProject, clips_dir: Path) -> ClipInventory:
    """Record operator-supplied clips. This is not a provider receipt or authorization."""
    _validate_plan_project(plan, project)
    root = _root(clips_dir)
    fingerprints = shot_fingerprints(plan)
    deadline = monotonic() + 120
    records = []
    remaining = MAX_TOTAL_BYTES
    for shot in project.shots:
        path = root / f"shot_{shot.shot_index:03d}.mp4"
        digest, size = _hash_clip(path, deadline=deadline, limit=min(MAX_CLIP_BYTES, remaining))
        stream = _probe(path, deadline)
        if abs(_duration(stream) - shot.duration_seconds) > TOLERANCE_SECONDS:
            raise AssemblyError("Clip duration does not match the recorded shot.")
        # Recheck after probing: the inventory must describe the inspected bytes.
        if _hash_clip(path, deadline=deadline, limit=size) != (digest, size):
            raise AssemblyError("Clip changed during inspection.")
        remaining -= size
        records.append(ClipRecord(
            shot_index=shot.shot_index, job_id=shot.job.id, input_sha256=fingerprints[shot.shot_index],
            clip_sha256=digest, byte_count=size,
        ))
    return ClipInventory(
        plan_id=plan.id, project_id=project.id, plan_sha256=_digest(plan.model_dump(mode="json")),
        clips=records,
    )


def compare_revision(
    source: PromptPlan, source_project: VideoProject, child: PromptPlan, child_project: VideoProject,
    inventory: ClipInventory, clips_dir: Path,
) -> dict:
    _validate_plan_project(source, source_project)
    _validate_plan_project(child, child_project)
    inventory = ClipInventory.model_validate(inventory.model_dump(mode="json"))
    if (child.id == source.id or child_project.id == source_project.id
            or not isinstance(child.meta, PlanMetaV2) or child.meta.revised_from != source.id
            or child.meta.revised_shot_index not in range(1, len(source_project.shots) + 1)
            or len(child_project.shots) != len(source_project.shots)):
        raise AssemblyError("Compare only a direct targeted revision and its separate draft project.")
    if (inventory.plan_id != source.id or inventory.project_id != source_project.id
            or inventory.plan_sha256 != _digest(source.model_dump(mode="json"))
            or len(inventory.clips) != len(source_project.shots)):
        raise AssemblyError("Inventory does not match the source plan and project.")
    before, after = shot_fingerprints(source), shot_fingerprints(child)
    root = _root(clips_dir)
    deadline = monotonic() + 120
    rows = []
    for record, old, new in zip(inventory.clips, source_project.shots, child_project.shots, strict=True):
        index = record.shot_index
        if record.job_id != old.job.id or record.input_sha256 != before[index]:
            raise AssemblyError("Inventory shot provenance differs from the source.")
        if index == child.meta.revised_shot_index:
            reason = "targeted_revision"
        elif before[index] != after[index]:
            reason = "recorded_inputs_changed"
        else:
            path = root / f"shot_{index:03d}.mp4"
            try:
                actual = _hash_clip(path, deadline=deadline, limit=record.byte_count)
            except (AssemblyError, OSError):
                actual = None
            reason = "matching_local_bytes" if actual == (record.clip_sha256, record.byte_count) else "clip_unverified"
        candidate = reason == "matching_local_bytes"
        rows.append({
            "shot_index": index, "source_job_id": old.job.id, "target_job_id": new.job.id,
            "status": "reuse_candidate" if candidate else "replacement_required",
            "reason": reason, "clip_sha256": record.clip_sha256 if candidate else None,
            "continuity_review_required": True,
        })
    return {
        "source_plan_id": source.id, "target_plan_id": child.id,
        "source_project_id": source_project.id, "target_project_id": child_project.id,
        "provenance": inventory.provenance, "shots": rows,
        "reuse_candidates": sum(r["status"] == "reuse_candidate" for r in rows),
        "replacement_required": sum(r["status"] == "replacement_required" for r in rows),
        "automatic_reuse": False, "live_dispatch": False,
        "limitations": [
            "Operator-attested local inventory only; no proof of generation or tenant authorization.",
            "Asset contents, provider runtime, visual continuity and subsequent file changes are not verified.",
        ],
    }


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_JSON_BYTES:
        raise AssemblyError("Use a bounded local JSON file.")
    with path.open("rb") as source:
        data = source.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise AssemblyError("JSON exceeds the local byte limit.")
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("record", "compare"):
        command = sub.add_parser(name)
        command.add_argument("--plan", required=True, type=Path)
        command.add_argument("--project", required=True, type=Path)
        command.add_argument("--clips-dir", required=True, type=Path)
        command.add_argument("--output", required=True, type=Path)
        if name == "compare":
            command.add_argument("--child-plan", required=True, type=Path)
            command.add_argument("--child-project", required=True, type=Path)
            command.add_argument("--inventory", required=True, type=Path)
    args = parser.parse_args()
    try:
        plan = PromptPlan.model_validate_json(_read(args.plan))
        project = VideoProject.model_validate_json(_read(args.project))
        if args.command == "record":
            result = record_inventory(plan, project, args.clips_dir).model_dump(mode="json")
        else:
            result = compare_revision(
                plan, project, PromptPlan.model_validate_json(_read(args.child_plan)),
                VideoProject.model_validate_json(_read(args.child_project)),
                ClipInventory.model_validate_json(_read(args.inventory)), args.clips_dir,
            )
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(result, output, indent=2, allow_nan=False)
    except (AssemblyError, DomainError, ValueError, OSError):
        parser.exit(1, "Local clip inventory failed; check trusted plan, project, clips and output.\n")


if __name__ == "__main__":
    main()
