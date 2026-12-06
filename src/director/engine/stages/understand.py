from __future__ import annotations

from director.core.config import Settings
from director.domain.models import Brief
from director.engine.context import PipelineContext
from director.engine.params import resolve_params
from director.llm.base import LLMClient, LLMRequest, generate_structured
from director.prompts.templates import PromptTemplates


def asset_dicts(ctx: PipelineContext) -> list[dict]:
    return [a.model_dump(mode="json") for a in ctx.request.assets]


class UnderstandStage:
    name = "understand"

    def __init__(self, llm: LLMClient, templates: PromptTemplates, settings: Settings) -> None:
        self._llm, self._templates, self._settings = llm, templates, settings

    async def run(self, ctx: PipelineContext) -> None:
        req = ctx.request
        variables = {
            "idea": req.idea,
            "platform": req.platform.value,
            "model_name": ctx.spec.display_name,
            "duration_hint": req.duration_seconds,
            "style_hint": req.style_hint,
            "language": req.language,
            "assets": asset_dicts(ctx),
        }
        llm_request = LLMRequest(
            stage=self.name,
            system=self._templates.render("understand.system"),
            user=self._templates.render("understand.user", **variables),
            schema=Brief,
            temperature=0.4,
            max_tokens=2000,
            context={"idea": req.idea, "platform": req.platform.value, "assets": asset_dicts(ctx)},
        )
        ctx.brief = await generate_structured(
            self._llm, llm_request, max_attempts=self._settings.llm_max_attempts
        )
        ctx.params = resolve_params(
            req,
            ctx.spec,
            suggested_duration=ctx.brief.suggested_duration_seconds,
            default_duration=self._settings.default_duration_seconds,
            max_duration=self._settings.max_duration_seconds,
            warnings=ctx.warnings,
        )
