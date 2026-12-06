"""Persisted draft video projects; no execution state transitions in this phase."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator

from director.domain.models import StrictBase


class ProjectRequest(StrictBase):
    plan_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")


class GenerationJob(StrictBase):
    id: str = Field(default_factory=lambda: f"job_{uuid4().hex}")
    status: Literal["blocked"] = "blocked"
    blocked_reason: Literal["gateway_unverified"] = "gateway_unverified"


class ProjectShot(StrictBase):
    shot_index: int = Field(ge=1)
    scene_index: int = Field(ge=1)
    duration_seconds: int = Field(ge=1, le=120)
    model_id: str
    job: GenerationJob = Field(default_factory=GenerationJob)


class VideoProject(StrictBase):
    id: str = Field(default_factory=lambda: f"project_{uuid4().hex}")
    plan_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status: Literal["draft"] = "draft"
    duration_seconds: int = Field(ge=1, le=120)
    shots: list[ProjectShot] = Field(min_length=1, max_length=60)

    @model_validator(mode="after")
    def _check_timeline(self) -> VideoProject:
        if [shot.shot_index for shot in self.shots] != list(range(1, len(self.shots) + 1)):
            raise ValueError("Project shot indices must be ordered and contiguous")
        if sum(shot.duration_seconds for shot in self.shots) != self.duration_seconds:
            raise ValueError("Project duration does not match shots")
        if len({shot.job.id for shot in self.shots}) != len(self.shots):
            raise ValueError("Duplicate generation job ID")
        return self
