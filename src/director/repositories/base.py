from __future__ import annotations

from typing import Protocol

from director.domain.execution import Attempt
from director.domain.models import PromptPlan
from director.domain.projects import VideoProject
from director.repositories.admission import AdmissionLimits


class PlanRepository(Protocol):
    """Every read/write is scoped by tenant."""

    async def start(self) -> None: ...

    async def aclose(self) -> None: ...

    async def ready(self) -> bool: ...

    async def save(self, tenant_id: str, plan: PromptPlan) -> None: ...

    async def get(self, tenant_id: str, plan_id: str) -> PromptPlan | None: ...

    async def reserve(self, tenant_id: str, key: str, fingerprint: str) -> PromptPlan | None:
        """Atomically reserve a new key (None), replay a completed plan, or raise a conflict."""
        ...

    async def complete(self, tenant_id: str, key: str, fingerprint: str, plan: PromptPlan) -> None:
        """Atomically persist the plan and mark the reservation completed."""
        ...

    async def fail(self, tenant_id: str, key: str, fingerprint: str) -> None:
        """Mark a pending reservation failed; never overwrite a completed result."""
        ...

    async def admit(self, tenant_id: str, limits: AdmissionLimits) -> str: ...

    async def release(self, tenant_id: str, token: str) -> None: ...

    async def create_project(self, tenant_id: str, project: VideoProject) -> VideoProject:
        """Atomically create a draft, or return the existing draft for this tenant and plan."""
        ...

    async def get_project(self, tenant_id: str, project_id: str) -> VideoProject | None: ...

    async def init_rehearsal_attempt(self, tenant_id: str, job_id: str) -> Attempt | None: ...

    async def get_rehearsal_attempt(self, tenant_id: str, job_id: str) -> Attempt | None: ...

    async def cas_rehearsal_attempt(self, tenant_id: str, previous: Attempt, updated: Attempt) -> bool: ...
