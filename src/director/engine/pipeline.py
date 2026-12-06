from __future__ import annotations

import logging
from collections.abc import Sequence
from time import perf_counter

from director.core.errors import DomainError, StageFailed
from director.engine.context import PipelineContext, Stage

logger = logging.getLogger(__name__)


class Pipeline:
    """Runs stages in order with timing and uniform error handling.

    New capabilities (keyframe generation, safety review, a critic pass...) are new Stage
    classes inserted into the list; nothing else changes.
    """

    def __init__(self, stages: Sequence[Stage]) -> None:
        self._stages = list(stages)

    async def run(self, ctx: PipelineContext) -> PipelineContext:
        for stage in self._stages:
            start = perf_counter()
            try:
                await stage.run(ctx)
            except DomainError:
                raise
            except Exception as exc:
                logger.exception("stage crashed", extra={"fields": {"stage": stage.name}})
                raise StageFailed(f"Stage '{stage.name}' failed unexpectedly.") from exc
            finally:
                ctx.timings_ms[stage.name] = round((perf_counter() - start) * 1000, 1)
        return ctx
