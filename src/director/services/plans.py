from __future__ import annotations

from director.core.errors import NotFound
from director.domain.models import IdeaRequest, PromptPlan
from director.engine.engine import PromptEngine
from director.repositories.base import PlanRepository


class PlanService:
    """Application layer: orchestrates engine + persistence. Routes and (later) workers call this,
    never the engine or repository directly."""

    def __init__(self, engine: PromptEngine, repo: PlanRepository) -> None:
        self._engine, self._repo = engine, repo

    async def create(self, tenant_id: str, request: IdeaRequest) -> PromptPlan:
        plan = await self._engine.create_plan(request, tenant_id=tenant_id)
        await self._repo.save(tenant_id, plan)
        return plan

    async def get(self, tenant_id: str, plan_id: str) -> PromptPlan:
        plan = await self._repo.get(tenant_id, plan_id)
        if plan is None:
            raise NotFound(f"Plan '{plan_id}' not found.")
        return plan

    async def recompile(self, tenant_id: str, plan_id: str, target_model: str) -> PromptPlan:
        source = await self.get(tenant_id, plan_id)
        plan = await self._engine.recompile(source, target_model)
        await self._repo.save(tenant_id, plan)
        return plan
