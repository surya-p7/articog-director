from __future__ import annotations

import asyncio

from director.core.config import Settings
from director.core.errors import PlanDeadlineExceeded, PlanInvalid
from director.domain.models import (
    CreativeBriefV2,
    IdeaRequest,
    LLMExecutionReport,
    PlanMeta,
    PlanMetaV2,
    PromptPlan,
    QualityReport,
    ShotPatch,
    ShotV2,
    TreatmentV2,
)
from director.engine.context import PipelineContext
from director.engine.params import resolve_params
from director.engine.pipeline import Pipeline
from director.engine.stages.bind_assets import BindAssetsStage
from director.engine.stages.compile import CompileStage
from director.engine.stages.inspect_assets import InspectAssetsStage
from director.engine.stages.plan import PlanStage
from director.engine.stages.quality import QualityStage
from director.engine.stages.understand import UnderstandStage
from director.intelligence.asset_images import AssetResolver
from director.llm.base import LLMClient
from director.llm.budget import CallBudget
from director.models.compilers.base import ASSET_TOKEN
from director.models.registry import ModelRegistry
from director.prompts.templates import PromptTemplates


class PromptEngine:
    """Idea (+ assets) -> PromptPlan. Stateless; persistence is the service layer's job."""

    def __init__(
        self, *, llm: LLMClient, templates: PromptTemplates, registry: ModelRegistry, settings: Settings,
        asset_resolver: AssetResolver | None = None
    ) -> None:
        if settings.asset_inspection:
            if asset_resolver is None or templates.version != "v2":
                raise ValueError("V2 image inspection requires a trusted asset resolver")
            if llm.provider == "fake" and settings.env != "test":
                raise ValueError("Image inspection requires a vision-capable provider")
            from PIL import Image  # noqa: F401 - verify optional dependency at startup
        self._llm, self._templates, self._registry, self._settings = llm, templates, registry, settings
        self._full = Pipeline(
            [
                InspectAssetsStage(llm, templates, settings, asset_resolver),
                UnderstandStage(llm, templates, settings),
                PlanStage(llm, templates, settings),
                BindAssetsStage(),
                CompileStage(registry),
                QualityStage(llm, templates, settings, registry),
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
                quality=ctx.quality,
                asset_observations=ctx.asset_observations,
                llm_execution=LLMExecutionReport(
                    logical_calls=ctx.budget.calls,
                    requested_output_tokens=ctx.budget.requested_output_tokens,
                    calls_by_stage=ctx.budget.calls_by_stage,
                ) if ctx.budget is not None else None,
            )
        return meta

    async def create_plan(self, request: IdeaRequest, *, tenant_id: str | None = None) -> PromptPlan:
        spec = self._registry.get(request.target_model)
        profile = self._registry.profile_for(spec.id, "1.0.0") if self._templates.version == "v2" else None
        ctx = PipelineContext(
            request=request, spec=spec, prompt_profile=profile, tenant_id=tenant_id,
            budget=CallBudget(self._settings.plan_max_llm_calls, self._settings.plan_max_output_tokens),
        )
        deadline = asyncio.timeout(self._settings.plan_timeout_s)
        try:
            async with deadline:
                await self._full.run(ctx)
        except TimeoutError as exc:
            if not deadline.expired():
                raise
            raise PlanDeadlineExceeded("Plan generation exceeded its execution deadline.") from exc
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
        meta_update = {"recompiled_from": plan.id, "timings_ms": ctx.timings_ms}
        if isinstance(plan.meta, PlanMetaV2):
            meta_update.update(
                quality=QualityReport(status="not_reassessed"), llm_execution=LLMExecutionReport(),
                revised_from=None, revised_shot_index=None,
            )
        return PromptPlan(
            request=request,
            params=params,
            brief=plan.brief,
            treatment=ctx.treatment,  # type: ignore[arg-type]
            prompts=ctx.prompts,
            warnings=warnings,
            meta=plan.meta.model_copy(update=meta_update),
        )


    async def revise_shot(self, plan: PromptPlan, patch: ShotPatch) -> PromptPlan:
        """Apply explicit creative edits to one V2 shot, preserving the source plan."""
        if (not isinstance(plan.treatment, TreatmentV2) or not isinstance(plan.meta, PlanMetaV2)
                or not isinstance(plan.brief, CreativeBriefV2) or plan.meta.prompt_version != "v2"):
            raise PlanInvalid("Shot revisions require a saved V2 creative plan.")
        spec = self._registry.get(plan.params.target_model)
        shots = plan.treatment.all_shots
        indices = [shot.index for shot in shots]
        if (not shots or indices != list(range(1, len(shots) + 1))
                or [p.shot_index for p in plan.prompts] != indices
                or sum(shot.duration_seconds for shot in shots) != plan.params.duration_seconds):
            raise PlanInvalid("Source shot timeline is inconsistent.")
        if patch.shot_index not in indices:
            raise PlanInvalid("Requested shot does not exist.")
        original = shots[patch.shot_index - 1]
        if patch.description is not None and (
            set(ASSET_TOKEN.findall(patch.description)) != set(ASSET_TOKEN.findall(original.description))
        ):
            raise PlanInvalid("Revised description must preserve existing asset tokens.")
        candidate = plan.treatment.model_copy(deep=True)
        updates = patch.model_dump(exclude={"shot_index"}, exclude_none=True)
        revised = ShotV2.model_validate(original.model_dump() | updates)
        if revised == original:
            raise PlanInvalid("Shot revision must change at least one creative field.")
        # Preserve duration, binding, continuity, audio and required constraint fields.
        for scene in candidate.scenes:
            for i, shot in enumerate(scene.shots):
                if shot.index == patch.shot_index:
                    scene.shots[i] = revised
        ctx = PipelineContext(
            request=plan.request.model_copy(deep=True), spec=spec,
            params=plan.params.model_copy(deep=True), brief=plan.brief.model_copy(deep=True),
            treatment=candidate, warnings=list(plan.warnings),
        )
        await self._compile_only.run(ctx)
        for previous, current in zip(plan.prompts, ctx.prompts, strict=True):
            if previous.shot_index != patch.shot_index:
                if previous != current:
                    raise PlanInvalid("Revision would change another compiled shot; recompile or replan first.")
            else:
                if (previous.model_id != current.model_id or previous.mode != current.mode
                        or previous.endpoint != current.endpoint or previous.duration_seconds != current.duration_seconds
                        or {k: v for k, v in previous.gateway_payload.items() if k != "prompt"}
                        != {k: v for k, v in current.gateway_payload.items() if k != "prompt"}):
                    raise PlanInvalid("Revision would change the shot execution settings.")
                if previous.prompt == current.prompt:
                    raise PlanInvalid("Revision does not change the compiled prompt.")
        ctx.warnings.append("Shot revised; inherited plan warnings may require review. Creative quality and continuity not reassessed.")
        return PromptPlan(
            request=ctx.request, params=ctx.params, brief=ctx.brief, treatment=candidate,
            prompts=ctx.prompts, warnings=ctx.warnings,
            meta=plan.meta.model_copy(update={
                "recompiled_from": None, "revised_from": plan.id, "revised_shot_index": patch.shot_index,
                "timings_ms": ctx.timings_ms, "quality": QualityReport(status="not_reassessed"),
                "llm_execution": LLMExecutionReport(),
            }, deep=True),
        )
