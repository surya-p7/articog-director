from __future__ import annotations

from typing import Any

from director.domain.enums import GenerationMode
from director.models.compilers.base import BaseVideoCompiler, CompileContext, ModeSelection


class SeedanceCompiler(BaseVideoCompiler):
    """Seedance (BytePlus ModelArk). Payload field names match the Articog gateway contract
    (docs: build guide §4.8 - confirm against the logged payloads for each model)."""

    def mode_notes(self, sel: ModeSelection, ctx: CompileContext, tags: dict[str, str]) -> list[str]:
        if sel.mode == GenerationMode.FIRST_LAST_FRAME:
            return ["The video starts exactly on the first frame image and ends on the last frame image."]
        if sel.mode == GenerationMode.IMAGE_TO_VIDEO:
            return ["The video starts exactly on the provided first frame image and animates from it."]
        if sel.mode == GenerationMode.REFERENCE_TO_VIDEO:
            labelled = []
            for b in sel.used:
                asset = ctx.assets[b.asset_id]
                labelled.append(f"{tags[b.asset_id]} is {asset.label or asset.role.value}")
            return ["References: " + "; ".join(labelled) + "."]
        return []

    def build_payload(
        self, *, prompt: str, duration: int, ctx: CompileContext, selection: ModeSelection
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "prompt": prompt,
            "aspect_ratio": ctx.params.aspect_ratio.value,
            "duration": duration,
            "resolution": ctx.params.resolution,
            "generate_audio": ctx.params.generate_audio,
        }
        urls = [str(ctx.assets[b.asset_id].url) for b in selection.used]
        if selection.mode == GenerationMode.IMAGE_TO_VIDEO:
            payload["image_url"] = urls[0]
        elif selection.mode == GenerationMode.FIRST_LAST_FRAME:
            payload["image_url"] = urls[0]
            payload["images_list"] = [urls[1]]
        elif selection.mode == GenerationMode.REFERENCE_TO_VIDEO:
            payload["images_list"] = urls
        return payload
