"""Provider-independent still-frame briefs derived from a saved V2 plan."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from director.domain.enums import AspectRatio, AssetRole
from director.domain.models import Composition, CreativeConstraint, StrictBase


class FrameReference(StrictBase):
    asset_id: str
    role: AssetRole
    label: str | None = None
    description: str | None = None


class FrameCharacter(StrictBase):
    name: str
    description: str
    asset_id: str | None = None


class FrameBrief(StrictBase):
    frame_id: str
    position: Literal["opening", "ending"]
    source: Literal["supplied_image", "still_to_design"]
    supplied_asset_id: str | None = None
    moment: str | None = None
    continuity_state: str | None = None


class ShotFrameBrief(StrictBase):
    shot_index: int
    scene_index: int
    start_seconds: int
    end_seconds: int
    description: str
    camera_context: str
    composition: Composition | None = None
    lighting: str | None = None
    characters: list[FrameCharacter]
    references: list[FrameReference]
    constraints: list[CreativeConstraint]
    opening: FrameBrief
    ending: FrameBrief


class BoundaryReview(StrictBase):
    from_shot: int
    to_shot: int
    scene_change: bool
    transition_context: str | None = None
    outgoing_state: str | None = None
    incoming_state: str | None = None
    status: Literal["states_available", "state_missing"]
    automatic_reuse: Literal[False] = False


class KeyframePlan(StrictBase):
    plan_id: str
    version: Literal["1"] = "1"
    aspect_ratio: AspectRatio
    duration_seconds: int
    visual_style: str
    color_palette: list[str]
    identity_constraints: list[CreativeConstraint]
    must_avoid: list[str]
    shots: list[ShotFrameBrief] = Field(min_length=1, max_length=60)
    boundaries: list[BoundaryReview]
    generation_enabled: Literal[False] = False
