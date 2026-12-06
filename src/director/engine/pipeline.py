from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from time import perf_counter

from director.core.errors import DomainError, StageFailed
from director.core.metrics import STAGES, bounded, current_metrics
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
            outcome = 'error'
            try:
                await stage.run(ctx)
                outcome = 'success'
            except asyncio.CancelledError:
                outcome = 'cancelled'
                raise
            except DomainError:
                raise
            except Exception as exc:
                logger.error("stage crashed", extra={"fields": {"stage": bounded(stage.name, STAGES),
                                                              "error_type": type(exc).__name__}})
                raise StageFailed(f"Stage '{stage.name}' failed unexpectedly.") from exc
            finally:
                elapsed = perf_counter() - start
                ctx.timings_ms[stage.name] = round(elapsed * 1000, 1)
                metrics = current_metrics.get()
                if metrics is not None:
                    metrics.stage.labels(bounded(stage.name, STAGES), outcome).observe(elapsed)
        return ctx
