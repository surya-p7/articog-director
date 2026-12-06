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

from director.domain.enums import AssetUsage, GenerationMode
from director.domain.models import (
    Asset,
    AssetBinding,
    CompiledPrompt,
    ResolvedParams,
    Shot,
    Treatment,
)
from director.models.spec import ModelSpec

ASSET_TOKEN = re.compile(r"\[\[asset:([A-Za-z0-9_-]+)\]\]")


@dataclass(frozen=True)
class CompileContext:
    spec: ModelSpec
    params: ResolvedParams
    treatment: Treatment
    assets: Mapping[str, Asset]


@dataclass(frozen=True)
class ModeSelection:
    mode: GenerationMode
    used: list[AssetBinding]
    dropped: list[AssetBinding]


class BaseVideoCompiler(ABC):
    def compile_shot(self, shot: Shot, ctx: CompileContext) -> CompiledPrompt:
        warnings: list[str] = []
        selection = self.select_mode(shot, ctx, warnings)
        duration = self._clamp_duration(shot, ctx.spec, warnings)
        prompt = self.render_prompt(shot, ctx, selection)
        prompt = self._fit_length(prompt, ctx.spec, shot, warnings)
        payload = self.build_payload(prompt=prompt, duration=duration, ctx=ctx, selection=selection)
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
