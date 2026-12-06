from __future__ import annotations

from typing import Protocol

from director.domain.models import PromptPlan


class PlanRepository(Protocol):
    """Every read/write is scoped by tenant. The Postgres implementation (next phase) will
    enforce the same scoping in SQL."""

    async def save(self, tenant_id: str, plan: PromptPlan) -> None: ...

    async def get(self, tenant_id: str, plan_id: str) -> PromptPlan | None: ...
