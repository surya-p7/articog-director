from __future__ import annotations

from director.domain.models import PromptPlan


class InMemoryPlanRepository:
    """Development/test storage. Lost on restart and not shared between processes."""

    def __init__(self) -> None:
        self._plans: dict[tuple[str, str], PromptPlan] = {}

    async def start(self) -> None:
        pass

    async def aclose(self) -> None:
        pass

    async def ready(self) -> bool:
        return True

    async def save(self, tenant_id: str, plan: PromptPlan) -> None:
        self._plans[(tenant_id, plan.id)] = plan.model_copy(deep=True)

    async def get(self, tenant_id: str, plan_id: str) -> PromptPlan | None:
        plan = self._plans.get((tenant_id, plan_id))
        return plan.model_copy(deep=True) if plan else None
