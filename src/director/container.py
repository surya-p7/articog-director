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
from director.repositories.admission import AdmissionLimits
from director.repositories.base import PlanRepository
from director.repositories.memory import InMemoryPlanRepository
from director.repositories.postgres import PostgresPlanRepository
from director.services.plans import PlanService
from director.services.projects import ProjectService


@dataclass
class Container:
    settings: Settings
    llm: LLMClient
    registry: ModelRegistry
    plans: PlanService
    repo: PlanRepository
    projects: ProjectService

    async def start(self) -> None:
        await self.repo.start()

    async def ready(self) -> bool:
        return await self.repo.ready()

    async def aclose(self) -> None:
        try:
            await self.repo.aclose()
        finally:
            await self.llm.aclose()


def build_container(settings: Settings, *, asset_resolver: AssetResolver | None = None) -> Container:
    llm = build_llm(settings)
    registry = build_default_registry()
    templates = PromptTemplates(settings.prompt_version)
    engine = PromptEngine(llm=llm, templates=templates, registry=registry, settings=settings,
                          asset_resolver=asset_resolver)
    repo: PlanRepository
    if settings.storage_backend == "postgres":
        assert settings.database_url is not None
        repo = PostgresPlanRepository(
            dsn=settings.database_url.get_secret_value(),
            min_size=settings.database_pool_min, max_size=settings.database_pool_max,
            timeout_s=settings.database_timeout_s,
        )
    else:
        repo = InMemoryPlanRepository()
    limits = AdmissionLimits(
        settings.tenant_requests_per_minute, settings.tenant_concurrency, settings.global_concurrency
    ) if settings.admission_enabled else None
    return Container(
        settings=settings, llm=llm, registry=registry, plans=PlanService(engine, repo, limits),
        repo=repo, projects=ProjectService(repo, limits),
    )
