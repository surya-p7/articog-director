from __future__ import annotations

from director.core.errors import PlanInvalid
from director.domain.models import TreatmentV2
from director.engine.context import PipelineContext
from director.models.compilers.base import CompileContext
from director.models.registry import ModelRegistry


class CompileStage:
    """Treatment + bindings -> one gateway-ready job per shot, for the target model."""

    name = "compile"

    def __init__(self, registry: ModelRegistry) -> None:
        self._registry = registry

    async def run(self, ctx: PipelineContext) -> None:
        assert ctx.treatment is not None and ctx.params is not None
        compiler = self._registry.compiler_for(ctx.spec)
        cctx = CompileContext(
            spec=ctx.spec,
            params=ctx.params,
            treatment=ctx.treatment,
            assets={a.id: a for a in ctx.request.assets},
            brief=ctx.brief,
        )
        ctx.prompts = [compiler.compile_shot(shot, cctx) for shot in ctx.treatment.all_shots]
        if isinstance(ctx.treatment, TreatmentV2):
            if sum(p.duration_seconds for p in ctx.prompts) != ctx.params.duration_seconds:
                raise PlanInvalid("Compiled timeline does not match the resolved runtime; replan required.")
