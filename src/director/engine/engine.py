from __future__ import annotations

from director.core.config import Settings
from director.core.errors import PlanInvalid
from director.domain.models import CreativeBriefV2, IdeaRequest, PlanMeta, PlanMetaV2, PromptPlan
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

    def _meta(self, ctx: PipelineContext) -> PlanMeta:
        meta = PlanMeta(
            prompt_version=self._templates.version,
            llm_provider=self._llm.provider,
            llm_model=self._llm.model,
            timings_ms=ctx.timings_ms,
        )
        if ctx.prompt_profile is not None and isinstance(ctx.brief, CreativeBriefV2):
            return PlanMetaV2(
                **meta.model_dump(),
                planning_model_id=ctx.spec.id,
                model_profile_version=ctx.prompt_profile.version,
                creative_playbook=ctx.brief.content_type.value,
            )
        return meta

    async def create_plan(self, request: IdeaRequest) -> PromptPlan:
        spec = self._registry.get(request.target_model)
        profile = self._registry.profile_for(spec.id, "1.0.0") if self._templates.version == "v2" else None
        ctx = await self._full.run(PipelineContext(request=request, spec=spec, prompt_profile=profile))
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
        if params.duration_seconds != plan.params.duration_seconds or any(
            not spec.min_duration <= shot.duration_seconds <= spec.max_duration
            for shot in plan.treatment.all_shots
        ) or sum(shot.duration_seconds for shot in plan.treatment.all_shots) != params.duration_seconds:
            raise PlanInvalid("Target model cannot preserve the planned timeline; replan required.")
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
            meta=plan.meta.model_copy(
                update={"recompiled_from": plan.id, "timings_ms": ctx.timings_ms}
            ),
        )
