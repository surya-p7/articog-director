"""Bounded semantic review. One repair batch at most; technical constraints stay in code."""
from __future__ import annotations

from director.core.config import Settings
from director.core.errors import PlanInvalid
from director.domain.models import (
    QualityReport,
    QualityReviewDraft,
    RepairDraft,
    ShotV2,
    TreatmentV2,
)
from director.engine.context import PipelineContext
from director.engine.stages.compile import CompileStage
from director.intelligence.context_builder import capability_context, request_context
from director.llm.base import LLMClient, LLMRequest, generate_structured
from director.models.compilers.base import ASSET_TOKEN
from director.models.registry import ModelRegistry
from director.prompts.templates import PromptTemplates


class QualityStage:
    name = "quality"

    def __init__(
        self, llm: LLMClient, templates: PromptTemplates, settings: Settings, registry: ModelRegistry
    ) -> None:
        self._llm = llm
        self._templates = templates
        self._settings = settings
        self._compile = CompileStage(registry)

    def _should_review(self, ctx: PipelineContext) -> bool:
        if self._settings.quality_review == "always":
            return True
        return self._settings.quality_review == "auto" and (
            len(ctx.prompts) >= 4
            or bool(ctx.request.assets)
            or any(p.warnings for p in ctx.prompts)
        )

    async def _review(self, ctx: PipelineContext) -> QualityReviewDraft:
        assert ctx.brief is not None and ctx.params is not None and ctx.treatment is not None
        indices = {p.shot_index for p in ctx.prompts}

        def check(review: QualityReviewDraft) -> QualityReviewDraft:
            if any(issue.shot_index not in indices for issue in review.issues):
                raise ValueError("Review must reference existing shot indices.")
            return review

        request = LLMRequest(
            stage="critique",
            system=self._templates.render("critique.system"),
            user=self._templates.render(
                "critique.user",
                request_data=request_context(ctx.request, ctx.asset_observations),
                brief=ctx.brief.model_dump(mode="json"),
                params=ctx.params.model_dump(mode="json"),
                capabilities=capability_context(ctx.spec),
                shots=[
                    {"shot_index": p.shot_index, "duration": p.duration_seconds,
                     "mode": p.mode, "prompt": p.prompt, "warnings": p.warnings}
                    for p in ctx.prompts
                ],
            ),
            schema=QualityReviewDraft,
            temperature=0.2,
            max_tokens=1800,
        )
        return await generate_structured(
            self._llm, request, max_attempts=1, post=check, budget=ctx.budget
        )

    async def run(self, ctx: PipelineContext) -> None:
        if self._templates.version != "v2":
            return
        assert isinstance(ctx.treatment, TreatmentV2)
        if not self._should_review(ctx):
            ctx.quality = QualityReport(status="skipped")
            return

        review = await self._review(ctx)
        if not review.issues:
            ctx.quality = QualityReport(status="accepted")
            return
        targets = {issue.shot_index for issue in review.issues}
        if len(targets) > 3:
            raise PlanInvalid("Creative review requires broader replanning; targeted repair is limited to three shots.")
        shots = {shot.index: shot for shot in ctx.treatment.all_shots}
        request = LLMRequest(
            stage="repair",
            system=self._templates.render("repair.system"),
            user=self._templates.render(
                "repair.user",
                request_data=request_context(ctx.request, ctx.asset_observations),
                brief=ctx.brief.model_dump(mode="json"),
                params=ctx.params.model_dump(mode="json"),
                issues=[issue.model_dump(mode="json") for issue in review.issues],
                shots=[shots[i].model_dump(mode="json") for i in sorted(targets)],
            ),
            schema=RepairDraft,
            temperature=0.3,
            max_tokens=2500,
        )

        def check(repair: RepairDraft) -> RepairDraft:
            ids = [patch.shot_index for patch in repair.patches]
            if set(ids) != targets or len(ids) != len(targets):
                raise ValueError("Return exactly one patch for each requested shot.")
            for patch in repair.patches:
                if patch.description is not None:
                    original = set(ASSET_TOKEN.findall(shots[patch.shot_index].description))
                    proposed = set(ASSET_TOKEN.findall(patch.description))
                    if original != proposed:
                        raise ValueError("Repair must preserve the existing description asset tokens.")
            return repair

        repair = await generate_structured(
            self._llm, request, max_attempts=1, post=check, budget=ctx.budget
        )
        # Construct a validated copy; do not modify indices, duration, assets, bindings,
        # continuity, voiceover, audio or required constraints.
        candidate = ctx.treatment.model_copy(deep=True)
        patches = {patch.shot_index: patch for patch in repair.patches}
        for scene in candidate.scenes:
            for i, shot in enumerate(scene.shots):
                if shot.index in patches:
                    updates = patches[shot.index].model_dump(exclude={"shot_index"}, exclude_none=True)
                    scene.shots[i] = ShotV2.model_validate(shot.model_dump() | updates)
        ctx.treatment = candidate
        await self._compile.run(ctx)
        after = await self._review(ctx)
        if after.issues:
            raise PlanInvalid("Creative review still found material defects after one targeted repair.")
        ctx.quality = QualityReport(
            status="repaired", repaired_shots=sorted(targets), initial_issue_count=len(review.issues)
        )
