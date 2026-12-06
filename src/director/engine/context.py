from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from director.domain.models import (
    AssetObservation,
    Brief,
    CompiledPrompt,
    IdeaRequest,
    QualityReport,
    ResolvedParams,
    Treatment,
)
from director.llm.budget import CallBudget
from director.models.prompt_profile import ModelPromptProfile
from director.models.spec import ModelSpec


@dataclass
class PipelineContext:
    """Mutable state passed through the stages of one run."""

    request: IdeaRequest
    spec: ModelSpec
    params: ResolvedParams | None = None
    budget: CallBudget | None = None
    quality: QualityReport | None = None
    tenant_id: str | None = None
    asset_observations: list[AssetObservation] = field(default_factory=list)
    prompt_profile: ModelPromptProfile | None = None
    brief: Brief | None = None
    treatment: Treatment | None = None
    prompts: list[CompiledPrompt] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    timings_ms: dict[str, float] = field(default_factory=dict)


class Stage(Protocol):
    name: str

    async def run(self, ctx: PipelineContext) -> None: ...
