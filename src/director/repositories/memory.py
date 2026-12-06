from __future__ import annotations

from time import monotonic
from uuid import uuid4

from director.core.errors import NotFound, PlanConflict, StorageUnavailable
from director.domain.execution import Attempt, valid_successor
from director.domain.models import PromptPlan
from director.domain.projects import VideoProject
from director.repositories.admission import AdmissionLimits
from director.repositories.idempotency import Reservation


class InMemoryPlanRepository:
    """Development/test storage. Lost on restart and not shared between processes."""

    def __init__(self) -> None:
        self._plans: dict[tuple[str, str], PromptPlan] = {}
        self._reservations: dict[tuple[str, str], Reservation] = {}
        self._admitted: dict[str, tuple[int, int]] = {}
        self._active: dict[str, str] = {}
        self._projects: dict[tuple[str, str], VideoProject] = {}
        self._project_by_plan: dict[tuple[str, str], str] = {}
        self._rehearsal_attempts: dict[tuple[str, str], Attempt] = {}

    async def start(self) -> None:
        pass

    async def aclose(self) -> None:
        pass

    async def ready(self) -> bool:
        return True

    async def save(self, tenant_id: str, plan: PromptPlan) -> None:
        if (tenant_id, plan.id) in self._plans:
            raise PlanConflict("A plan with this identifier already exists.")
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

    async def admit(self, tenant_id: str, limits: AdmissionLimits) -> str:
        # No await between checks and updates: atomic within one event loop.
        window = int(monotonic() // 60)
        previous, count = self._admitted.get(tenant_id, (window, 0))
        if previous != window:
            count = 0
        limits.check(
            admitted=count,
            tenant_active=sum(t == tenant_id for t in self._active.values()),
            global_active=len(self._active),
        )
        token = uuid4().hex
        self._admitted[tenant_id] = (window, count + 1)
        self._active[token] = tenant_id
        return token

    async def release(self, tenant_id: str, token: str) -> None:
        if self._active.get(token) == tenant_id:
            del self._active[token]

    async def create_project(self, tenant_id: str, project: VideoProject) -> VideoProject:
        plan_slot = (tenant_id, project.plan_id)
        if plan_slot not in self._plans:
            raise NotFound("Plan not found.")
        existing = self._project_by_plan.get(plan_slot)
        if existing is not None:
            return self._projects[(tenant_id, existing)].model_copy(deep=True)
        slot = (tenant_id, project.id)
        if slot in self._projects:
            raise PlanConflict("Project identifier already exists.")
        self._projects[slot] = project.model_copy(deep=True)
        self._project_by_plan[plan_slot] = project.id
        return project.model_copy(deep=True)

    async def get_project(self, tenant_id: str, project_id: str) -> VideoProject | None:
        project = self._projects.get((tenant_id, project_id))
        return project.model_copy(deep=True) if project else None

    async def init_rehearsal_attempt(self, tenant_id: str, job_id: str) -> Attempt | None:
        if not any(
            owner == tenant_id and any(shot.job.id == job_id for shot in project.shots)
            for (owner, _), project in self._projects.items()
        ):
            return None
        return self._rehearsal_attempts.setdefault((tenant_id, job_id), Attempt(job_id))

    async def get_rehearsal_attempt(self, tenant_id: str, job_id: str) -> Attempt | None:
        return self._rehearsal_attempts.get((tenant_id, job_id))

    async def cas_rehearsal_attempt(self, tenant_id: str, previous: Attempt, updated: Attempt) -> bool:
        slot = (tenant_id, previous.job_id)
        if not valid_successor(previous, updated) or self._rehearsal_attempts.get(slot) != previous:
            return False
        self._rehearsal_attempts[slot] = updated
        return True
