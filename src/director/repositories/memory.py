from __future__ import annotations

from director.core.errors import PlanConflict, StorageUnavailable
from director.domain.models import PromptPlan
from director.repositories.idempotency import Reservation


class InMemoryPlanRepository:
    """Development/test storage. Lost on restart and not shared between processes."""

    def __init__(self) -> None:
        self._plans: dict[tuple[str, str], PromptPlan] = {}
        self._reservations: dict[tuple[str, str], Reservation] = {}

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

    async def reserve(self, tenant_id: str, key: str, fingerprint: str) -> PromptPlan | None:
        slot = (tenant_id, key)
        existing = self._reservations.get(slot)
        if existing is None:
            self._reservations[slot] = Reservation(fingerprint)
            return None
        plan_id = existing.replay_id(fingerprint)
        plan = self._plans.get((tenant_id, plan_id))
        if plan is None:
            raise StorageUnavailable("Completed request result is unavailable.")
        return plan.model_copy(deep=True)

    async def complete(self, tenant_id: str, key: str, fingerprint: str, plan: PromptPlan) -> None:
        slot = (tenant_id, key)
        if self._reservations.get(slot) != Reservation(fingerprint):
            raise StorageUnavailable("Request reservation is unavailable.")
        plan_slot = (tenant_id, plan.id)
        if plan_slot in self._plans:
            raise PlanConflict("A plan with this identifier already exists.")
        # No await between the two writes: atomic within one event loop.
        self._plans[plan_slot] = plan.model_copy(deep=True)
        self._reservations[slot] = Reservation(fingerprint, "completed", plan.id)

    async def fail(self, tenant_id: str, key: str, fingerprint: str) -> None:
        slot = (tenant_id, key)
        if self._reservations.get(slot) == Reservation(fingerprint):
            self._reservations[slot] = Reservation(fingerprint, "failed")
