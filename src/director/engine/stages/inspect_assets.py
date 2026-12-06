"""Inspect authorized image bytes once, using the shared LLM budget."""
from __future__ import annotations

import asyncio
import json

from director.core.config import Settings
from director.core.errors import PlanInvalid
from director.domain.enums import AssetKind
from director.domain.models import AssetInspectionDraft
from director.engine.context import PipelineContext
from director.intelligence.asset_images import MAX_BYTES, AssetResolver, normalize_image
from director.llm.base import LLMClient, LLMRequest, generate_structured
from director.prompts.templates import PromptTemplates


class InspectAssetsStage:
    name = "inspect_assets"

    def __init__(
        self, llm: LLMClient, templates: PromptTemplates, settings: Settings, resolver: AssetResolver | None
    ) -> None:
        self._llm, self._templates, self._settings, self._resolver = llm, templates, settings, resolver

    async def run(self, ctx: PipelineContext) -> None:
        if not self._settings.asset_inspection:
            return
        assets = [a for a in ctx.request.assets if a.kind == AssetKind.IMAGE]
        if not assets:
            return
        if self._resolver is None or not ctx.tenant_id:
            raise PlanInvalid("Authorized image resolver and tenant context are required.")
        if len(assets) > 4:
            raise PlanInvalid("Image inspection supports at most four images per plan.")
        images = []
        for asset in assets:
            resolved = await self._resolver.resolve_image(ctx.tenant_id, asset.id, max_bytes=MAX_BYTES)
            if (resolved.tenant_id != ctx.tenant_id or resolved.asset_id != asset.id
                    or resolved.canonical_url != str(asset.url)):
                raise PlanInvalid("Resolved image does not match the authorized request asset.")
            images.append(await asyncio.to_thread(normalize_image, asset.id, resolved.data))
        ids = {a.id for a in assets}

        def check(draft: AssetInspectionDraft) -> AssetInspectionDraft:
            observed = [o.asset_id for o in draft.observations]
            if set(observed) != ids or len(observed) != len(ids):
                raise ValueError("Return one observation for each supplied image asset ID.")
            return draft

        request = LLMRequest(
            stage=self.name,
            system=self._templates.render("inspect_assets.system"),
            user=json.dumps({"assets": [{"id": a.id, "role": a.role.value, "label": a.label} for a in assets]}),
            schema=AssetInspectionDraft, temperature=0.2, max_tokens=2200,
            images=tuple(images),
        )
        result = await generate_structured(self._llm, request, max_attempts=1, post=check, budget=ctx.budget)
        ctx.asset_observations = result.observations
