from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable

from director.core.errors import DomainError, InvalidIdempotencyKey, NotFound
from director.core.metrics import current_metrics
from director.domain.keyframes import KeyframePlan
from director.domain.models import IdeaRequest, PromptPlan, ShotPatch
from director.engine.engine import PromptEngine
from director.engine.keyframes import build_keyframe_plan
from director.repositories.admission import AdmissionLimits
from director.repositories.base import PlanRepository

logger = logging.getLogger(__name__)


def request_identity(key: str, operation: str, body: dict) -> tuple[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9._~-]{1,128}", key):
        raise InvalidIdempotencyKey("Idempotency-Key must contain 1–128 URL-safe ASCII characters.")
    fingerprint = json.dumps(
        {"operation": operation, "body": body}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(key.encode()).hexdigest(), hashlib.sha256(fingerprint.encode()).hexdigest()


class PlanService:
    """Application layer: orchestrates engine + persistence with tenant-scoped idempotency."""

    def __init__(self, engine: PromptEngine, repo: PlanRepository, limits: AdmissionLimits | None = None) -> None:
        self._engine, self._repo = engine, repo
        self._limits = limits

    async def _execute(
        self, tenant_id: str, key: str | None, operation: str, body: dict,
        produce: Callable[[], Awaitable[PromptPlan]],
    ) -> PromptPlan:
        # Admission precedes idempotency reservation so a 429 never poisons the key.
        if self._limits is None:
            return await self._execute_reserved(tenant_id, key, operation, body, produce)
        token = await self._repo.admit(tenant_id, self._limits)
        try:
            return await self._execute_reserved(tenant_id, key, operation, body, produce)
        finally:
            try:
                await self._repo.release(tenant_id, token)
            except DomainError:
                # Retain the slot on uncertain release; do not mask the plan outcome.
                logger.warning("Could not release request admission")
                metrics = current_metrics.get()
                if metrics is not None:
                    metrics.cleanup_failures.labels("admission_release").inc()

    async def _execute_reserved(
        self, tenant_id: str, key: str | None, operation: str, body: dict,
        produce: Callable[[], Awaitable[PromptPlan]],
    ) -> PromptPlan:
        if key is None:
            plan = await produce()
            await self._repo.save(tenant_id, plan)
            return plan
        key_hash, fingerprint = request_identity(key, operation, body)
        existing = await self._repo.reserve(tenant_id, key_hash, fingerprint)
        if existing is not None:
            metrics = current_metrics.get()
            if metrics is not None:
                metrics.replays.labels(operation).inc()
            return existing
        try:
            plan = await produce()
            await self._repo.complete(tenant_id, key_hash, fingerprint, plan)
        except Exception:
            # A commit acknowledgement may be lost. fail() only changes pending rows;
            # completed rows remain replayable. Cancellation/crash leaves pending.
            try:
                await self._repo.fail(tenant_id, key_hash, fingerprint)
            except DomainError:
                logger.warning("Could not record idempotent request failure")
                metrics = current_metrics.get()
                if metrics is not None:
                    metrics.cleanup_failures.labels("idempotency_failure").inc()
            raise
        return plan

    async def create(
        self, tenant_id: str, request: IdeaRequest, *, idempotency_key: str | None = None
    ) -> PromptPlan:
        return await self._execute(
            tenant_id, idempotency_key, "create", request.model_dump(mode="json"),
            lambda: self._engine.create_plan(request, tenant_id=tenant_id),
        )

    async def get(self, tenant_id: str, plan_id: str) -> PromptPlan:
        plan = await self._repo.get(tenant_id, plan_id)
        if plan is None:
            raise NotFound(f"Plan '{plan_id}' not found.")
        return plan

    async def keyframes(self, tenant_id: str, plan_id: str) -> KeyframePlan:
        return build_keyframe_plan(await self.get(tenant_id, plan_id))

    async def recompile(
        self, tenant_id: str, plan_id: str, target_model: str, *, idempotency_key: str | None = None
    ) -> PromptPlan:
        async def produce() -> PromptPlan:
            source = await self.get(tenant_id, plan_id)
            return await self._engine.recompile(source, target_model)

        return await self._execute(
            tenant_id, idempotency_key, "recompile", {"plan_id": plan_id, "target_model": target_model}, produce,
        )


    async def revise_shot(
        self, tenant_id: str, plan_id: str, patch: ShotPatch, *, idempotency_key: str | None = None
    ) -> PromptPlan:
        async def produce() -> PromptPlan:
            source = await self.get(tenant_id, plan_id)
            return await self._engine.revise_shot(source, patch)

        return await self._execute(
            tenant_id, idempotency_key, "revise_shot", {"plan_id": plan_id, "patch": patch.model_dump(mode="json")},
            produce,
        )
