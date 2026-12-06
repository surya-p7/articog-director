"""Tenant-scoped immutable JSONB plan persistence with a bounded asyncpg pool."""
from __future__ import annotations

import asyncio
from typing import Any

from pydantic import ValidationError

from director.core.errors import PlanConflict, StorageUnavailable
from director.domain.models import PromptPlan
from director.repositories.postgres_schema import SCHEMA_VERSION, VERSION_QUERY

INSERT_PLAN = """
INSERT INTO director.plans (tenant_id, plan_id, created_at, payload)
VALUES ($1, $2, $3, $4::jsonb)
ON CONFLICT (tenant_id, plan_id) DO NOTHING
RETURNING plan_id
"""
GET_PLAN = "SELECT payload::text FROM director.plans WHERE tenant_id = $1 AND plan_id = $2"
READINESS_QUERY = "SELECT plan_id FROM director.plans WHERE tenant_id = $1 AND plan_id = $2 LIMIT 1"


class PostgresPlanRepository:
    def __init__(self, *, dsn: str, min_size: int, max_size: int, timeout_s: float) -> None:
        self._dsn = dsn
        self._min_size, self._max_size, self._timeout = min_size, max_size, timeout_s
        self._pool: Any = None

    async def start(self) -> None:
        import asyncpg

        if self._pool is not None:
            return
        try:
            async with asyncio.timeout(self._timeout):
                self._pool = await asyncpg.create_pool(
                    self._dsn, min_size=self._min_size, max_size=self._max_size,
                    timeout=self._timeout, command_timeout=self._timeout,
                )
            if not await self.ready():
                raise StorageUnavailable("Database schema is unavailable; run the Director migration.")
        except (asyncpg.PostgresError, OSError, TimeoutError, StorageUnavailable):
            await self.aclose()
            raise StorageUnavailable("Database startup failed; check connectivity and migration.") from None

    async def aclose(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            try:
                async with asyncio.timeout(self._timeout):
                    await pool.close()
            except TimeoutError:
                pool.terminate()

    async def ready(self) -> bool:
        import asyncpg

        if self._pool is None:
            return False
        try:
            async with self._pool.acquire(timeout=self._timeout) as conn:
                if await conn.fetchval(VERSION_QUERY) != SCHEMA_VERSION:
                    return False
                await conn.fetchval(READINESS_QUERY, "", "")
                return True
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            return False

    def _require_pool(self) -> Any:
        if self._pool is None:
            raise StorageUnavailable("Database is not ready.")
        return self._pool

    async def save(self, tenant_id: str, plan: PromptPlan) -> None:
        import asyncpg

        pool = self._require_pool()
        try:
            async with pool.acquire(timeout=self._timeout) as conn:
                inserted = await conn.fetchval(
                    INSERT_PLAN, tenant_id, plan.id, plan.created_at, plan.model_dump_json()
                )
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise StorageUnavailable("Could not persist the plan.") from None
        if inserted is None:
            raise PlanConflict("A plan with this identifier already exists.")

    async def get(self, tenant_id: str, plan_id: str) -> PromptPlan | None:
        import asyncpg

        pool = self._require_pool()
        try:
            async with pool.acquire(timeout=self._timeout) as conn:
                payload = await conn.fetchval(GET_PLAN, tenant_id, plan_id)
            if payload is None:
                return None
            plan = PromptPlan.model_validate_json(payload)
            if plan.id != plan_id:
                raise StorageUnavailable("Stored plan is inconsistent.")
            return plan
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError, ValidationError):
            raise StorageUnavailable("Could not retrieve the plan.") from None
