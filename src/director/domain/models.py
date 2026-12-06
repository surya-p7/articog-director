"""Domain models.

Three groups:
  * request models  - what API clients send (strict: unknown fields are rejected)
  * LLM contracts   - what we ask the language model to produce (Brief, *Draft); lenient on extras
  * stored models   - Treatment, CompiledPrompt, PromptPlan (what we persist and return)

LLM output is never trusted: it is validated into the *Draft types and then converted
into the stored types by deterministic code.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from director.domain.enums import AspectRatio, AssetKind, AssetRole, AssetUsage, Platform


class Base(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class StrictBase(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ----------------------------------------------------------------- requests


class Asset(StrictBase):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$", description="Stable id used to reference the asset.")
    kind: AssetKind = AssetKind.IMAGE
    url: HttpUrl
    role: AssetRole = AssetRole.REFERENCE
    label: str | None = Field(
        default=None, max_length=80, description="Short name, e.g. 'our cold brew can'."
    )
    description: str | None = Field(default=None, max_length=400)


class IdeaRequest(StrictBase):
    idea: str = Field(min_length=3, max_length=4000)
    assets: list[Asset] = Field(default_factory=list, max_length=14)
    target_model: str = "seedance-2.5"
    platform: Platform = Platform.GENERIC
    aspect_ratio: AspectRatio | None = None
    duration_seconds: int | None = Field(default=None, ge=2, le=120)
    resolution: str | None = Field(default=None, max_length=10)
    generate_audio: bool = True
    style_hint: str | None = Field(default=None, max_length=300)
    language: str = Field(default="en", max_length=16)

    @model_validator(mode="after")
    def _unique_asset_ids(self) -> IdeaRequest:
        ids = [a.id for a in self.assets]
        if len(ids) != len(set(ids)):
            raise ValueError("asset ids must be unique")
        return self


class RecompileRequest(StrictBase):
    target_model: str


# --------------------------------------------------------------- LLM contracts


class Brief(Base):
    """Structured understanding of the user's idea."""

    goal: str = Field(description="What the video must achieve, one sentence.")
    audience: str
    tone: list[str] = Field(min_length=1, max_length=6, description="Adjectives, e.g. ['warm', 'energetic'].")
    key_message: str
    subject: str = Field(description="The main subject / product / character.")
    setting: str = Field(description="Where and when it happens.")
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(
        default_factory=list, description="Gaps in the idea that you filled with a reasonable default."
    )
    suggested_duration_seconds: int | None = Field(default=None, ge=3, le=120)


class CharacterSpec(Base):
    name: str
    description: str = Field(description="Fixed visual description reused in every shot for consistency.")
    asset_id: str | None = Field(default=None, description="Asset that shows this character, if any.")


class StyleBible(Base):
    visual_style: str = Field(description="Overall look: medium, film stock, grading, texture.")
    color_palette: list[str] = Field(default_factory=list, max_length=6)
    lighting: str | None = None
    camera_language: str | None = Field(default=None, description="Typical lens / movement vocabulary.")
    audio_direction: str | None = Field(default=None, description="Music and sound design direction.")


class ShotDraft(Base):
    duration_seconds: int = Field(ge=1, le=60)
    description: str = Field(
        min_length=10,
        description="What is visible. Refer to assets with the token [[asset:ID]].",
    )
    camera: str = Field(description="Framing and camera movement.")
    lighting: str | None = None
    audio: str | None = Field(default=None, description="Sound effects / music for this shot.")
    voiceover: str | None = None
    transition: str | None = None
    asset_ids: list[str] = Field(default_factory=list, description="Ids of assets that appear in this shot.")


class SceneDraft(Base):
    title: str
    purpose: str
    shots: list[ShotDraft] = Field(min_length=1)


class TreatmentDraft(Base):
    logline: str
    style: StyleBible
    characters: list[CharacterSpec] = Field(default_factory=list)
    scenes: list[SceneDraft] = Field(min_length=1)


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


# ------------------------------------------------------------- stored models


class AssetBinding(Base):
    asset_id: str
    usage: AssetUsage


class Shot(ShotDraft):
    index: int
    scene_index: int
    bindings: list[AssetBinding] = Field(default_factory=list)


class Scene(Base):
    index: int
    title: str
    purpose: str
    shots: list[Shot]


class Treatment(Base):
    logline: str
    style: StyleBible
    characters: list[CharacterSpec] = Field(default_factory=list)
    scenes: list[Scene]

    @property
    def all_shots(self) -> list[Shot]:
        return [shot for scene in self.scenes for shot in scene.shots]


class ShotV2(Shot, ShotDraftV2):
    """Stored creative shot with legacy compiler-compatible fields."""


class SceneV2(Scene):
    shots: list[ShotV2]


class TreatmentV2(Treatment):
    scenes: list[SceneV2]


class ResolvedParams(Base):
    target_model: str
    duration_seconds: int
    aspect_ratio: AspectRatio
    resolution: str
    generate_audio: bool


class CompiledPrompt(Base):
    shot_index: int
    model_id: str
    mode: str
    endpoint: str = Field(description="Gateway endpoint to POST to.")
    prompt: str
    gateway_payload: dict[str, Any]
    duration_seconds: int
    warnings: list[str] = Field(default_factory=list)


class PlanMeta(Base):
    prompt_version: str
    llm_provider: str
    llm_model: str
    timings_ms: dict[str, float] = Field(default_factory=dict)
    recompiled_from: str | None = None


class QualityIssue(StrictBase):
    shot_index: int = Field(ge=1)
    category: str = Field(min_length=1, max_length=80)
    repair_instruction: str = Field(min_length=1, max_length=600)


class QualityReviewDraft(StrictBase):
    issues: list[QualityIssue] = Field(max_length=12)


class ShotPatch(StrictBase):
    shot_index: int = Field(ge=1)
    description: str | None = Field(default=None, min_length=10, max_length=1500)
    camera: str | None = Field(default=None, min_length=1, max_length=300)
    lighting: str | None = Field(default=None, min_length=1, max_length=300)
    composition: Composition | None = None
    motion: MotionDirection | None = None
    temporal_direction: TemporalDirection | None = None

    @model_validator(mode="after")
    def _nonempty_patch(self) -> ShotPatch:
        if not self.model_dump(exclude={"shot_index"}, exclude_none=True):
            raise ValueError("Patch must change at least one creative field")
        return self


class RepairDraft(StrictBase):
    patches: list[ShotPatch] = Field(min_length=1, max_length=3)


class QualityReport(Base):
    status: Literal["skipped", "accepted", "repaired", "not_reassessed"]
    repaired_shots: list[int] = Field(default_factory=list)
    initial_issue_count: int = 0


class LLMExecutionReport(Base):
    logical_calls: int = 0
    requested_output_tokens: int = 0
    calls_by_stage: dict[str, int] = Field(default_factory=dict)


class AssetObservation(StrictBase):
    asset_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    visible_subject: str = Field(min_length=1, max_length=500)
    appearance: list[str] = Field(default_factory=list, max_length=8)
    identity_details: list[str] = Field(default_factory=list, max_length=8)
    uncertainties: list[str] = Field(default_factory=list, max_length=8)


class AssetInspectionDraft(StrictBase):
    observations: list[AssetObservation] = Field(min_length=1, max_length=4)


class PlanMetaV2(PlanMeta):
    revised_from: str | None = None
    revised_shot_index: int | None = Field(default=None, ge=1)
    planning_model_id: str
    model_profile_version: str
    creative_playbook: str
    quality: QualityReport | None = None
    llm_execution: LLMExecutionReport | None = None
    asset_observations: list[AssetObservation] = Field(default_factory=list)


class PromptPlan(Base):
    id: str = Field(default_factory=lambda: f"plan_{uuid4().hex[:16]}")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    request: IdeaRequest
    params: ResolvedParams
    brief: Brief | CreativeBriefV2
    treatment: Treatment | TreatmentV2
    prompts: list[CompiledPrompt]
    warnings: list[str] = Field(default_factory=list)
    meta: PlanMeta | PlanMetaV2
