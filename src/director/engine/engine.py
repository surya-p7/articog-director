from __future__ import annotations

from director.core.config import Settings
from director.domain.models import IdeaRequest, PlanMeta, PromptPlan
from director.engine.context import PipelineContext
from director.engine.params import resolve_params
from director.engine.pipeline import Pipeline
from director.engine.stages.bind_assets import BindAssetsStage
from director.engine.stages.compile import CompileStage
from director.engine.stages.plan import PlanStage
from director.engine.stages.understand import UnderstandStage
from director.llm.base import LLMClient
from director.models.registry import ModelRegistry
from director.prompts.templates import PromptTemplates


class PromptEngine:
    """Idea (+ assets) -> PromptPlan. Stateless; persistence is the service layer's job."""

    def __init__(
        self, *, llm: LLMClient, templates: PromptTemplates, registry: ModelRegistry, settings: Settings
    ) -> None:
        self._llm, self._templates, self._registry, self._settings = llm, templates, registry, settings
        self._full = Pipeline(
            [
                UnderstandStage(llm, templates, settings),
                PlanStage(llm, templates, settings),
                BindAssetsStage(),
                CompileStage(registry),
            ]
        )
        self._compile_only = Pipeline([CompileStage(registry)])

    def _meta(self, ctx: PipelineContext, recompiled_from: str | None = None) -> PlanMeta:
        return PlanMeta(
            prompt_version=self._templates.version,
            llm_provider=self._llm.provider,
            llm_model=self._llm.model,
            timings_ms=ctx.timings_ms,
            recompiled_from=recompiled_from,
        )

    async def create_plan(self, request: IdeaRequest) -> PromptPlan:
        spec = self._registry.get(request.target_model)
        ctx = await self._full.run(PipelineContext(request=request, spec=spec))
        assert ctx.params and ctx.brief and ctx.treatment
        return PromptPlan(
            request=request,
            params=ctx.params,
            brief=ctx.brief,
            treatment=ctx.treatment,
            prompts=ctx.prompts,
            warnings=ctx.warnings,
            meta=self._meta(ctx),
        )

    async def recompile(self, plan: PromptPlan, target_model: str) -> PromptPlan:
        """Re-target an existing treatment at another model. No LLM call: fast, free, repeatable."""
        spec = self._registry.get(target_model)
        request = plan.request.model_copy(
            update={"target_model": target_model, "duration_seconds": plan.params.duration_seconds}
        )
        warnings: list[str] = []
        params = resolve_params(
            request,
            spec,
            suggested_duration=None,
            default_duration=self._settings.default_duration_seconds,
            max_duration=self._settings.max_duration_seconds,
            warnings=warnings,
        )
        ctx = PipelineContext(
            request=request,
            spec=spec,
            params=params,
            brief=plan.brief,
            treatment=plan.treatment.model_copy(deep=True),
            warnings=warnings,
        )
        await self._compile_only.run(ctx)
        return PromptPlan(
            request=request,
            params=params,
            brief=plan.brief,
            treatment=ctx.treatment,  # type: ignore[arg-type]
            prompts=ctx.prompts,
            warnings=warnings,
            meta=self._meta(ctx, recompiled_from=plan.id),
        )
