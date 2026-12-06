from __future__ import annotations

from typing import Protocol

from director.domain.models import PromptPlan


class PlanRepository(Protocol):
    """Every read/write is scoped by tenant."""

    async def start(self) -> None: ...

    async def aclose(self) -> None: ...

    async def ready(self) -> bool: ...

    async def save(self, tenant_id: str, plan: PromptPlan) -> None: ...

    async def get(self, tenant_id: str, plan_id: str) -> PromptPlan | None: ...
