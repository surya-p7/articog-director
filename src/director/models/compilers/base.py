"""Prompt compilers turn a model-agnostic Shot into a model-specific gateway job.

To support a new video model: add a ModelSpec, subclass BaseVideoCompiler (usually only
`build_payload` and `style_notes`), and register both. The engine does not change.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from director.core.errors import PlanInvalid
from director.domain.enums import AssetKind, AssetRole, AssetUsage, GenerationMode
from director.domain.models import (
    Asset,
    AssetBinding,
    Brief,
    CompiledPrompt,
    CreativeBriefV2,
    ResolvedParams,
    Shot,
    ShotV2,
    Treatment,
)
from director.models.compilers.segments import PromptSegment, fit_segments
from director.models.spec import ModelSpec

ASSET_TOKEN = re.compile(r"\[\[asset:([A-Za-z0-9_-]+)\]\]")


@dataclass(frozen=True)
class CompileContext:
    spec: ModelSpec
    params: ResolvedParams
    treatment: Treatment
    assets: Mapping[str, Asset]
    brief: Brief | None = None


@dataclass(frozen=True)
class ModeSelection:
    mode: GenerationMode
    used: list[AssetBinding]
    dropped: list[AssetBinding]


class BaseVideoCompiler(ABC):
    def compile_shot(self, shot: Shot, ctx: CompileContext) -> CompiledPrompt:
        warnings: list[str] = []
        if isinstance(shot, ShotV2):
            selection = self.select_mode_v2(shot, ctx, warnings)
            duration = shot.duration_seconds
            if not ctx.spec.min_duration <= duration <= ctx.spec.max_duration:
                raise PlanInvalid("Shot duration is incompatible with the target model; replan required.")
            prompt = self.render_v2(shot, ctx, selection, warnings)
        else:
            selection = self.select_mode(shot, ctx, warnings)
            duration = self._clamp_duration(shot, ctx.spec, warnings)
            prompt = self.render_prompt(shot, ctx, selection)
            prompt = self._fit_length(prompt, ctx.spec, shot, warnings)
        payload = self.build_payload(prompt=prompt, duration=duration, ctx=ctx, selection=selection)
        if isinstance(shot, ShotV2):
            self.validate_payload(payload, prompt, duration, ctx, selection)
        return CompiledPrompt(
            shot_index=shot.index,
            model_id=ctx.spec.id,
            mode=selection.mode.value,
            endpoint=ctx.spec.endpoints[selection.mode],
            prompt=prompt,
            gateway_payload=payload,
            duration_seconds=duration,
            warnings=warnings,
        )

    def select_mode_v2(self, shot: ShotV2, ctx: CompileContext, warnings: list[str]) -> ModeSelection:
        spec = ctx.spec
        for binding in shot.bindings:
            if binding.asset_id not in ctx.assets or ctx.assets[binding.asset_id].kind != AssetKind.IMAGE:
                raise PlanInvalid("Shot binding must reference a supplied image.")
        first = [b for b in shot.bindings if b.usage == AssetUsage.FIRST_FRAME]
        last = [b for b in shot.bindings if b.usage == AssetUsage.LAST_FRAME]
        refs = [b for b in shot.bindings if b.usage == AssetUsage.REFERENCE]
        if len(first) > 1 or len(last) > 1 or len({b.asset_id for b in shot.bindings}) != len(shot.bindings):
            raise PlanInvalid("Duplicate or ambiguous shot image bindings.")
        required_roles = {AssetRole.PRODUCT, AssetRole.CHARACTER, AssetRole.LOGO}
        required = [b for b in refs if ctx.assets[b.asset_id].role in required_roles]
        optional = [b for b in refs if b not in required]
        if last:
            if not first or GenerationMode.FIRST_LAST_FRAME not in spec.endpoints:
                raise PlanInvalid("Last-frame conditioning requires a compatible first frame and model.")
            mode, used = GenerationMode.FIRST_LAST_FRAME, first + last
        elif first:
            if GenerationMode.IMAGE_TO_VIDEO not in spec.endpoints:
                raise PlanInvalid("Target model cannot honor the first-frame binding.")
            mode, used = GenerationMode.IMAGE_TO_VIDEO, first
        elif refs and GenerationMode.REFERENCE_TO_VIDEO in spec.endpoints and spec.max_reference_images > 0:
            mode = GenerationMode.REFERENCE_TO_VIDEO
            if len(required) > spec.max_reference_images:
                raise PlanInvalid("Required image references exceed the model reference limit.")
            used = (required + optional)[:spec.max_reference_images]
        else:
            mode, used = GenerationMode.TEXT_TO_VIDEO, []
        if mode not in spec.endpoints:
            raise PlanInvalid("No compatible generation mode is registered.")
        dropped = [b for b in shot.bindings if b not in used]
        if any(b in required for b in dropped):
            raise PlanInvalid("Target model cannot preserve required product, character or logo conditioning.")
        if dropped:
            warnings.append("Optional image references were dropped; only text descriptions remain.")
        return ModeSelection(mode=mode, used=used, dropped=dropped)

    def render_v2(
        self, shot: ShotV2, ctx: CompileContext, sel: ModeSelection, warnings: list[str]
    ) -> str:
        style = ctx.treatment.style
        tags = (
            {b.asset_id: f"@Image{i}" for i, b in enumerate(sel.used, 1)}
            if sel.mode == GenerationMode.REFERENCE_TO_VIDEO else {}
        )
        bound = {b.asset_id for b in shot.bindings}
        segments: list[PromptSegment] = []

        def add(text: str | None, *, required: bool = False, priority: int = 0) -> None:
            if not text:
                return

            def substitute(match: re.Match[str]) -> str:
                asset_id = match.group(1)
                if asset_id not in ctx.assets or asset_id not in bound:
                    raise PlanInvalid("Prompt contains an unknown or unbound asset token.")
                asset = ctx.assets[asset_id]
                return tags.get(asset_id, asset.label or asset.role.value)

            resolved = ASSET_TOKEN.sub(substitute, text)
            if "[[asset:" in resolved:
                raise PlanInvalid("Prompt contains a malformed asset token.")
            segments.append(PromptSegment(resolved, required, priority))

        for note in self.mode_notes(sel, ctx, tags):
            add(note, required=True)
        add(shot.description, required=True)
        if shot.motion:
            add(f"Action: {shot.motion.primary_action}", required=True)
            if shot.motion.environment_motion:
                add(f"Environment motion: {shot.motion.environment_motion}", priority=70)
        if shot.temporal_direction:
            t = shot.temporal_direction
            add(f"Opening: {t.opening}. Progression: {t.progression}. Ending: {t.ending}.", required=True)
        add(f"Camera: {shot.camera}", required=True)
        if shot.composition:
            values = [shot.composition.framing, shot.composition.angle, shot.composition.subject_placement]
            if any(values):
                add("Composition: " + ", ".join(v for v in values if v), priority=80)
        if shot.continuity:
            for label, state in (("Incoming state", shot.continuity.incoming_state),
                                 ("Outgoing state", shot.continuity.outgoing_state)):
                if state:
                    add(f"{label}: {state}", required=True)
        for ch in ctx.treatment.characters:
            if ch.asset_id in bound or re.search(r"\\b" + re.escape(ch.name) + r"\\b", shot.description, re.I):
                tag = f" ({tags[ch.asset_id]})" if ch.asset_id in tags else ""
                add(f"Character {ch.name}{tag}: {ch.description}", required=True)
        if isinstance(ctx.brief, CreativeBriefV2):
            for instruction in ctx.brief.must_avoid:
                add(f"Avoid: {instruction}", required=True)
            for constraint in ctx.brief.identity_constraints:
                add(f"Identity where applicable: {constraint.instruction}", required=constraint.required, priority=90)
        for constraint in shot.constraints:
            add(f"Constraint: {constraint.instruction}", required=constraint.required, priority=90)
        add(style.visual_style, priority=80)
        lighting = shot.lighting or style.lighting
        if lighting:
            add(f"Lighting: {lighting}", priority=70)
        if style.color_palette:
            add("Color palette: " + ", ".join(style.color_palette), priority=50)
        if ctx.params.generate_audio and ctx.spec.supports_audio:
            audio = shot.audio or style.audio_direction
            if audio:
                add(f"Audio: {audio}", priority=70)
            if shot.voiceover:
                add(f'Voiceover: "{shot.voiceover}"', required=True)
        for binding in sel.dropped:
            asset = ctx.assets[binding.asset_id]
            if asset.description:
                add(f"Visual reference: {asset.label or asset.role.value}: {asset.description}", priority=30)
        for note in self.style_notes(ctx):
            add(note, priority=20)
        return fit_segments(segments, ctx.spec.max_prompt_chars, warnings)

    def validate_payload(
        self, payload: dict[str, Any], prompt: str, duration: int, ctx: CompileContext, selection: ModeSelection
    ) -> None:
        if not prompt or len(prompt) > ctx.spec.max_prompt_chars:
            raise PlanInvalid("Compiled prompt is empty or exceeds the registered limit.")
        if selection.mode not in ctx.spec.endpoints:
            raise PlanInvalid("Compiled mode is not supported.")
        if ctx.params.aspect_ratio not in ctx.spec.aspect_ratios or ctx.params.resolution not in ctx.spec.resolutions:
            raise PlanInvalid("Compiled parameters are incompatible with target model.")

    # ---------------------------------------------------------------- mode
    def select_mode(self, shot: Shot, ctx: CompileContext, warnings: list[str]) -> ModeSelection:
        spec, n = ctx.spec, shot.index
        first = next((b for b in shot.bindings if b.usage == AssetUsage.FIRST_FRAME), None)
        last = next((b for b in shot.bindings if b.usage == AssetUsage.LAST_FRAME), None)
        refs = [b for b in shot.bindings if b.usage == AssetUsage.REFERENCE]

        if (first or last) and refs and not spec.allows_frames_with_references:
            warnings.append(
                f"Shot {n}: {spec.display_name} cannot combine frame images with reference images; "
                "reference images are described in text instead."
            )
            refs = []
        if last and not first:
            warnings.append(f"Shot {n}: a last frame needs a first frame; the last frame was ignored.")
            last = None

        used: list[AssetBinding]
        if first and last and GenerationMode.FIRST_LAST_FRAME in spec.endpoints:
            mode, used = GenerationMode.FIRST_LAST_FRAME, [first, last]
        elif first and GenerationMode.IMAGE_TO_VIDEO in spec.endpoints:
            if last:
                warnings.append(
                    f"Shot {n}: {spec.display_name} has no first+last mode; the last frame was ignored."
                )
            mode, used = GenerationMode.IMAGE_TO_VIDEO, [first]
        elif refs and GenerationMode.REFERENCE_TO_VIDEO in spec.endpoints and spec.max_reference_images > 0:
            if len(refs) > spec.max_reference_images:
                warnings.append(
                    f"Shot {n}: only {spec.max_reference_images} reference images are supported; extras were dropped."
                )
            mode, used = GenerationMode.REFERENCE_TO_VIDEO, refs[: spec.max_reference_images]
        else:
            if first or last or refs:
                warnings.append(
                    f"Shot {n}: no image-conditioned mode available; assets are described in text."
                )
            mode, used = GenerationMode.TEXT_TO_VIDEO, []

        used_ids = {b.asset_id for b in used}
        dropped = [b for b in shot.bindings if b.asset_id not in used_ids]
        return ModeSelection(mode=mode, used=used, dropped=dropped)

    # -------------------------------------------------------------- prompt
    def render_prompt(self, shot: Shot, ctx: CompileContext, sel: ModeSelection) -> str:
        style = ctx.treatment.style
        tags = (
            {b.asset_id: f"@Image{i}" for i, b in enumerate(sel.used, 1)}
            if sel.mode == GenerationMode.REFERENCE_TO_VIDEO
            else {}
        )

        def resolve(text: str) -> str:
            def sub(match: re.Match[str]) -> str:
                asset_id = match.group(1)
                if asset_id in tags:
                    return tags[asset_id]
                asset = ctx.assets.get(asset_id)
                return (asset.label or asset.role.value) if asset else "the subject"

            return ASSET_TOKEN.sub(sub, text)

        parts = [f"{style.visual_style.rstrip('.')}."]
        parts.extend(self.mode_notes(sel, ctx, tags))
        parts.append(f"{resolve(shot.description).rstrip('.')}.")

        description_l = shot.description.lower()
        for ch in ctx.treatment.characters:
            if (
                ch.asset_id and ch.asset_id in {b.asset_id for b in shot.bindings}
            ) or ch.name.lower() in description_l:
                tag = f" ({tags[ch.asset_id]})" if ch.asset_id in tags else ""
                parts.append(f"Character {ch.name}{tag}: {ch.description.rstrip('.')}.")

        parts.append(f"Camera: {shot.camera.rstrip('.')}.")
        lighting = shot.lighting or style.lighting
        if lighting:
            parts.append(f"Lighting: {lighting.rstrip('.')}.")
        if style.color_palette:
            parts.append(f"Color palette: {', '.join(style.color_palette)}.")
        if ctx.params.generate_audio and ctx.spec.supports_audio:
            if shot.audio:
                parts.append(f"Audio: {shot.audio.rstrip('.')}.")
            if shot.voiceover:
                parts.append(f'Voiceover: "{shot.voiceover}"')
        notes = [
            f"{(ctx.assets[b.asset_id].label or ctx.assets[b.asset_id].role.value)}: "
            f"{ctx.assets[b.asset_id].description}"
            for b in sel.dropped
            if b.asset_id in ctx.assets and ctx.assets[b.asset_id].description
        ]
        if notes:
            parts.append("Visual notes: " + "; ".join(notes) + ".")
        parts.extend(self.style_notes(ctx))
        return " ".join(parts)

    def mode_notes(self, sel: ModeSelection, ctx: CompileContext, tags: dict[str, str]) -> list[str]:
        return []

    def style_notes(self, ctx: CompileContext) -> list[str]:
        return []

    # ------------------------------------------------------------- helpers
    @abstractmethod
    def build_payload(
        self, *, prompt: str, duration: int, ctx: CompileContext, selection: ModeSelection
    ) -> dict[str, Any]: ...

    @staticmethod
    def _clamp_duration(shot: Shot, spec: ModelSpec, warnings: list[str]) -> int:
        clamped = min(max(shot.duration_seconds, spec.min_duration), spec.max_duration)
        if clamped != shot.duration_seconds:
            warnings.append(
                f"Shot {shot.index}: duration {shot.duration_seconds}s adjusted to {clamped}s "
                f"({spec.display_name} supports {spec.min_duration}-{spec.max_duration}s)."
            )
        return clamped

    @staticmethod
    def _fit_length(prompt: str, spec: ModelSpec, shot: Shot, warnings: list[str]) -> str:
        if len(prompt) <= spec.max_prompt_chars:
            return prompt
        cut = prompt[: spec.max_prompt_chars]
        if ". " in cut:
            cut = cut.rsplit(". ", 1)[0] + "."
        warnings.append(
            f"Shot {shot.index}: prompt exceeded {spec.max_prompt_chars} characters and was shortened."
        )
        return cut
