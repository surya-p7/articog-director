"""Composition root: the only place concrete implementations are chosen and wired together."""

from __future__ import annotations

from dataclasses import dataclass

from director.core.config import Settings
from director.engine.engine import PromptEngine
from director.intelligence.asset_images import AssetResolver
from director.llm.base import LLMClient
from director.llm.factory import build_llm
from director.models.registry import ModelRegistry, build_default_registry
from director.prompts.templates import PromptTemplates
from director.repositories.memory import InMemoryPlanRepository
from director.services.plans import PlanService


@dataclass
class Container:
    settings: Settings
    llm: LLMClient
    registry: ModelRegistry
    plans: PlanService

    async def aclose(self) -> None:
        await self.llm.aclose()


def build_container(settings: Settings, *, asset_resolver: AssetResolver | None = None) -> Container:
    llm = build_llm(settings)
    registry = build_default_registry()
    templates = PromptTemplates(settings.prompt_version)
    engine = PromptEngine(llm=llm, templates=templates, registry=registry, settings=settings,
                          asset_resolver=asset_resolver)
    repo = InMemoryPlanRepository()  # swap for the Postgres repository in the next phase
    return Container(settings=settings, llm=llm, registry=registry, plans=PlanService(engine, repo))
