from __future__ import annotations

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
        )
        ctx.prompts = [compiler.compile_shot(shot, cctx) for shot in ctx.treatment.all_shots]
