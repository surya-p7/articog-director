"""Create a non-executable project from an authorized, immutable saved plan."""
from __future__ import annotations

import logging

from director.core.errors import DomainError, NotFound, PlanInvalid
from director.core.metrics import current_metrics
from director.domain.models import PromptPlan
from director.domain.projects import ProjectShot, VideoProject
from director.repositories.admission import AdmissionLimits
from director.repositories.base import PlanRepository

logger = logging.getLogger(__name__)


def project_from_plan(plan: PromptPlan) -> VideoProject:
    shots = plan.treatment.all_shots
    expected = list(range(1, len(shots) + 1))
    if not 1 <= len(shots) <= 60 or [shot.index for shot in shots] != expected:
        raise PlanInvalid("Plan does not contain a valid ordered shot timeline.")
    prompts = {prompt.shot_index: prompt for prompt in plan.prompts}
    if len(prompts) != len(plan.prompts) or sorted(prompts) != expected:
        raise PlanInvalid("Plan must have exactly one compiled prompt per shot.")
    if sum(shot.duration_seconds for shot in shots) != plan.params.duration_seconds:
        raise PlanInvalid("Plan duration does not match its shot timeline.")
    for shot in shots:
        prompt = prompts[shot.index]
        if (prompt.duration_seconds != shot.duration_seconds or prompt.model_id != plan.params.target_model
                or not prompt.endpoint or not prompt.prompt or prompt.gateway_payload.get("prompt") != prompt.prompt):
            raise PlanInvalid("Compiled prompt is inconsistent with its source shot.")
    return VideoProject(
        plan_id=plan.id, duration_seconds=plan.params.duration_seconds,
        shots=[ProjectShot(
            shot_index=shot.index, scene_index=shot.scene_index,
            duration_seconds=shot.duration_seconds, model_id=prompts[shot.index].model_id,
        ) for shot in shots],
    )


class ProjectService:
    def __init__(self, repo: PlanRepository, limits: AdmissionLimits | None = None) -> None:
        self._repo, self._limits = repo, limits

    async def create(self, tenant_id: str, plan_id: str) -> VideoProject:
        token = await self._repo.admit(tenant_id, self._limits) if self._limits is not None else None
        try:
            plan = await self._repo.get(tenant_id, plan_id)
            if plan is None:
                raise NotFound("Plan not found.")
            return await self._repo.create_project(tenant_id, project_from_plan(plan))
        finally:
            if token is not None:
                try:
                    await self._repo.release(tenant_id, token)
                except DomainError:
                    logger.warning("Could not release project admission")
                    metrics = current_metrics.get()
                    if metrics is not None:
                        metrics.cleanup_failures.labels("admission_release").inc()

    async def get(self, tenant_id: str, project_id: str) -> VideoProject:
        project = await self._repo.get_project(tenant_id, project_id)
        if project is None:
            raise NotFound("Project not found.")
        return project
