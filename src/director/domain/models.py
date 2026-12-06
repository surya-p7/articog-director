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
from typing import Any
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


class PromptPlan(Base):
    id: str = Field(default_factory=lambda: f"plan_{uuid4().hex[:16]}")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    request: IdeaRequest
    params: ResolvedParams
    brief: Brief
    treatment: Treatment
    prompts: list[CompiledPrompt]
    warnings: list[str] = Field(default_factory=list)
    meta: PlanMeta
