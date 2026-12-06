"""Version 2 creative contracts, independent of generation providers.

V1 contracts remain unchanged. V2 planning and compilation will be wired in separately.
"""
from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from director.domain.models import Base, Brief, SceneDraft, ShotDraft, TreatmentDraft


class ContentType(StrEnum):
    GENERAL = "general"
    PRODUCT_COMMERCIAL = "product_commercial"
    UGC = "ugc"
    CINEMATIC = "cinematic"
    FASHION = "fashion"
    ANIMATION = "animation"
    DOCUMENTARY = "documentary"


class CreativeConstraint(Base):
    """A creative requirement; priority is not a claim of technical feasibility."""

    instruction: str = Field(min_length=1, max_length=600)
    required: bool = True


class CreativeBriefV2(Brief):
    content_type: ContentType = ContentType.GENERAL
    narrative_strategy: str | None = Field(default=None, max_length=600)
    visual_medium: str | None = Field(default=None, max_length=200)
    identity_constraints: list[CreativeConstraint] = Field(default_factory=list, max_length=20)
    production_risks: list[str] = Field(default_factory=list, max_length=20)


class Composition(Base):
    framing: str | None = Field(default=None, max_length=200)
    angle: str | None = Field(default=None, max_length=200)
    subject_placement: str | None = Field(default=None, max_length=200)


class MotionDirection(Base):
    primary_action: str = Field(min_length=1, max_length=600)
    environment_motion: str | None = Field(default=None, max_length=400)


class TemporalDirection(Base):
    opening: str = Field(min_length=1, max_length=600)
    progression: str = Field(min_length=1, max_length=600)
    ending: str = Field(min_length=1, max_length=600)


class ContinuityState(Base):
    incoming_state: str | None = Field(default=None, max_length=600)
    outgoing_state: str | None = Field(default=None, max_length=600)


class ShotDraftV2(ShotDraft):
    purpose: str | None = Field(default=None, max_length=300)
    composition: Composition | None = None
    motion: MotionDirection | None = None
    temporal_direction: TemporalDirection | None = None
    continuity: ContinuityState | None = None
    constraints: list[CreativeConstraint] = Field(default_factory=list, max_length=20)


class SceneDraftV2(SceneDraft):
    shots: list[ShotDraftV2] = Field(min_length=1)


class TreatmentDraftV2(TreatmentDraft):
    scenes: list[SceneDraftV2] = Field(min_length=1)
