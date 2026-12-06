"""Pure derivation: no LLM, image generation, asset retrieval or video recompilation."""
from __future__ import annotations

import re

from director.core.errors import PlanInvalid
from director.domain.enums import AssetKind, AssetRole, AssetUsage
from director.domain.keyframes import (
    BoundaryReview,
    FrameBrief,
    FrameCharacter,
    FrameReference,
    KeyframePlan,
    ShotFrameBrief,
)
from director.domain.models import CreativeBriefV2, PromptPlan, ShotV2, TreatmentV2


def build_keyframe_plan(plan: PromptPlan) -> KeyframePlan:
    if (plan.meta.prompt_version != "v2" or not isinstance(plan.treatment, TreatmentV2)
            or not isinstance(plan.brief, CreativeBriefV2)):
        raise PlanInvalid("Keyframe briefs require a saved V2 creative plan.")
    treatment = plan.treatment
    shots = treatment.all_shots
    if (not 1 <= len(shots) <= 60
            or [shot.index for shot in shots] != list(range(1, len(shots) + 1))
            or sum(shot.duration_seconds for shot in shots) != plan.params.duration_seconds):
        raise PlanInvalid("Invalid source shot timeline.")
    assets = {asset.id: asset for asset in plan.request.assets}
    result: list[ShotFrameBrief] = []
    boundaries: list[BoundaryReview] = []
    cursor = 0
    for shot in shots:
        if not isinstance(shot, ShotV2):
            raise PlanInvalid("Keyframe briefs require V2 shot details.")
        bound = {binding.asset_id for binding in shot.bindings}
        if len(bound) != len(shot.bindings):
            raise PlanInvalid("Duplicate keyframe asset bindings.")
        supplied: dict[AssetUsage, str] = {}
        references = []
        for binding in shot.bindings:
            asset = assets.get(binding.asset_id)
            if asset is None or asset.kind != AssetKind.IMAGE:
                raise PlanInvalid("Keyframe binding must refer to a supplied image.")
            if binding.usage == AssetUsage.REFERENCE:
                if asset.role in (AssetRole.FIRST_FRAME, AssetRole.LAST_FRAME):
                    raise PlanInvalid("Boundary image cannot be an ordinary reference.")
                references.append(FrameReference(
                    asset_id=asset.id, role=asset.role, label=asset.label, description=asset.description,
                ))
            else:
                first = binding.usage == AssetUsage.FIRST_FRAME
                expected_role = AssetRole.FIRST_FRAME if first else AssetRole.LAST_FRAME
                if (binding.usage in supplied or asset.role != expected_role
                        or shot.index != (1 if first else len(shots))):
                    raise PlanInvalid("Invalid source boundary frame binding.")
                supplied[binding.usage] = asset.id
        characters = []
        for character in treatment.characters:
            if (character.asset_id in bound
                    or re.search(r"\b" + re.escape(character.name) + r"\b", shot.description, re.I)):
                # Preserve a reference only when it was actually bound to this shot.
                characters.append(FrameCharacter(
                    name=character.name, description=character.description,
                    asset_id=character.asset_id if character.asset_id in bound else None,
                ))
        temporal = shot.temporal_direction
        continuity = shot.continuity
        start = supplied.get(AssetUsage.FIRST_FRAME)
        end = supplied.get(AssetUsage.LAST_FRAME)
        opening = FrameBrief(
            frame_id=f"shot_{shot.index:03d}_opening", position="opening",
            source="supplied_image" if start else "still_to_design", supplied_asset_id=start,
            moment=temporal.opening if temporal else None,
            continuity_state=continuity.incoming_state if continuity else None,
        )
        ending = FrameBrief(
            frame_id=f"shot_{shot.index:03d}_ending", position="ending",
            source="supplied_image" if end else "still_to_design", supplied_asset_id=end,
            moment=temporal.ending if temporal else None,
            continuity_state=continuity.outgoing_state if continuity else None,
        )
        if result:
            previous = result[-1]
            outgoing, incoming = previous.ending.continuity_state, opening.continuity_state
            boundaries.append(BoundaryReview(
                from_shot=previous.shot_index, to_shot=shot.index,
                scene_change=previous.scene_index != shot.scene_index,
                transition_context=shots[shot.index - 2].transition,
                outgoing_state=outgoing, incoming_state=incoming,
                status="states_available" if outgoing and incoming else "state_missing",
            ))
        result.append(ShotFrameBrief(
            shot_index=shot.index, scene_index=shot.scene_index,
            start_seconds=cursor, end_seconds=cursor + shot.duration_seconds,
            description=shot.description, camera_context=shot.camera,
            composition=shot.composition, lighting=shot.lighting or treatment.style.lighting,
            characters=characters, references=references, constraints=shot.constraints,
            opening=opening, ending=ending,
        ))
        cursor += shot.duration_seconds
    # A supplied boundary must never silently disappear.
    expected_frames = {a.id for a in assets.values() if a.role in (AssetRole.FIRST_FRAME, AssetRole.LAST_FRAME)}
    actual_frames = {frame.supplied_asset_id for item in result for frame in (item.opening, item.ending)
                     if frame.supplied_asset_id is not None}
    if expected_frames != actual_frames:
        raise PlanInvalid("Source boundary frames are incomplete.")
    return KeyframePlan(
        plan_id=plan.id, aspect_ratio=plan.params.aspect_ratio, duration_seconds=cursor,
        visual_style=treatment.style.visual_style, color_palette=treatment.style.color_palette,
        identity_constraints=plan.brief.identity_constraints, must_avoid=plan.brief.must_avoid,
        shots=result, boundaries=boundaries,
    )
