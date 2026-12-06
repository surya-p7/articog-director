from __future__ import annotations

from typing import Any

from director.core.errors import PlanInvalid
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

    def validate_payload(
        self, payload: dict[str, Any], prompt: str, duration: int, ctx: CompileContext, selection: ModeSelection
    ) -> None:
        super().validate_payload(payload, prompt, duration, ctx, selection)
        expected: dict[str, Any] = {
            "prompt": prompt,
            "aspect_ratio": ctx.params.aspect_ratio.value,
            "duration": duration,
            "resolution": ctx.params.resolution,
            "generate_audio": ctx.params.generate_audio,
        }
        urls = [str(ctx.assets[b.asset_id].url) for b in selection.used]
        if selection.mode == GenerationMode.IMAGE_TO_VIDEO:
            if len(urls) != 1:
                raise PlanInvalid("Image-to-video requires one frame.")
            expected["image_url"] = urls[0]
        elif selection.mode == GenerationMode.FIRST_LAST_FRAME:
            if len(urls) != 2:
                raise PlanInvalid("First/last frame mode requires two frames.")
            expected["image_url"], expected["images_list"] = urls[0], [urls[1]]
        elif selection.mode == GenerationMode.REFERENCE_TO_VIDEO:
            if not 1 <= len(urls) <= ctx.spec.max_reference_images:
                raise PlanInvalid("Invalid reference image count.")
            expected["images_list"] = urls
        elif urls:
            raise PlanInvalid("Text-to-video must not carry image bindings.")
        if payload != expected:
            raise PlanInvalid("Compiled payload violates the registered Seedance gateway contract.")
