"""Tenant-scoped immutable JSONB plan persistence with a bounded asyncpg pool."""
from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from director.core.errors import PlanConflict, StorageUnavailable
from director.domain.models import PromptPlan
from director.repositories.admission import AdmissionLimits
from director.repositories.idempotency import Reservation
from director.repositories.postgres_schema import SCHEMA_VERSION, VERSION_QUERY

INSERT_PLAN = """
INSERT INTO director.plans (tenant_id, plan_id, created_at, payload)
VALUES ($1, $2, $3, $4::jsonb)
ON CONFLICT (tenant_id, plan_id) DO NOTHING
RETURNING plan_id
"""
GET_PLAN = "SELECT payload::text FROM director.plans WHERE tenant_id = $1 AND plan_id = $2"
RESERVE = """
INSERT INTO director.idempotency (tenant_id, key_hash, fingerprint, status)
VALUES ($1, $2, $3, 'pending')
ON CONFLICT (tenant_id, key_hash) DO NOTHING
RETURNING key_hash
"""
GET_RESERVATION = """
SELECT fingerprint, status, plan_id FROM director.idempotency
WHERE tenant_id = $1 AND key_hash = $2
"""
COMPLETE = """
UPDATE director.idempotency SET status = 'completed', plan_id = $4, updated_at = now()
WHERE tenant_id = $1 AND key_hash = $2 AND fingerprint = $3 AND status = 'pending'
RETURNING key_hash
"""
FAIL = """
UPDATE director.idempotency SET status = 'failed', updated_at = now()
WHERE tenant_id = $1 AND key_hash = $2 AND fingerprint = $3 AND status = 'pending'
"""
# One short transaction serializes admission decisions across workers. Never hold
# a connection or an advisory lock during LLM execution.
ADMISSION_LOCK = 914287302
WINDOW = "SELECT floor(extract(epoch FROM clock_timestamp()) / 60)::bigint"
GET_WINDOW = "SELECT window_id, admitted FROM director.admission_windows WHERE tenant_id = $1"
COUNT_ACTIVE = """
SELECT count(*) AS total, count(*) FILTER (WHERE tenant_id = $1) AS tenant
FROM director.admission_active
"""
UPDATE_WINDOW = """
INSERT INTO director.admission_windows (tenant_id, window_id, admitted) VALUES ($1, $2, $3)
ON CONFLICT (tenant_id) DO UPDATE SET window_id = EXCLUDED.window_id, admitted = EXCLUDED.admitted
"""
ADD_ACTIVE = "INSERT INTO director.admission_active (token, tenant_id) VALUES ($1, $2)"
RELEASE_ACTIVE = "DELETE FROM director.admission_active WHERE token = $1 AND tenant_id = $2"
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
                await conn.fetchrow(GET_RESERVATION, "", "")
                await conn.fetchrow(GET_WINDOW, "")
                await conn.fetchrow(COUNT_ACTIVE, "")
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

    async def reserve(self, tenant_id: str, key: str, fingerprint: str) -> PromptPlan | None:
        import asyncpg

        pool = self._require_pool()
        try:
            async with pool.acquire(timeout=self._timeout) as conn:
                async with conn.transaction(isolation="read_committed"):
                    if await conn.fetchval(RESERVE, tenant_id, key, fingerprint) is not None:
                        return None
                    row = await conn.fetchrow(GET_RESERVATION, tenant_id, key)
                    if row is None:
                        raise StorageUnavailable("Request reservation is unavailable.")
                    plan_id = Reservation(row["fingerprint"], row["status"], row["plan_id"]).replay_id(fingerprint)
                    payload = await conn.fetchval(GET_PLAN, tenant_id, plan_id)
                    if payload is None:
                        raise StorageUnavailable("Completed request result is unavailable.")
                    plan = PromptPlan.model_validate_json(payload)
                    if plan.id != plan_id:
                        raise StorageUnavailable("Stored plan is inconsistent.")
                    return plan
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError, ValidationError):
            raise StorageUnavailable("Could not reserve or retrieve the request.") from None

    async def complete(self, tenant_id: str, key: str, fingerprint: str, plan: PromptPlan) -> None:
        import asyncpg

        pool = self._require_pool()
        try:
            async with pool.acquire(timeout=self._timeout) as conn:
                async with conn.transaction():
                    inserted = await conn.fetchval(
                        INSERT_PLAN, tenant_id, plan.id, plan.created_at, plan.model_dump_json()
                    )
                    if inserted is None:
                        raise PlanConflict("A plan with this identifier already exists.")
                    updated = await conn.fetchval(COMPLETE, tenant_id, key, fingerprint, plan.id)
                    if updated is None:
                        raise StorageUnavailable("Request reservation is unavailable.")
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise StorageUnavailable("Could not complete the request.") from None

    async def fail(self, tenant_id: str, key: str, fingerprint: str) -> None:
        import asyncpg

        pool = self._require_pool()
        try:
            async with pool.acquire(timeout=self._timeout) as conn:
                await conn.execute(FAIL, tenant_id, key, fingerprint)
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise StorageUnavailable("Could not record request failure.") from None

    async def admit(self, tenant_id: str, limits: AdmissionLimits) -> str:
        import asyncpg

        pool = self._require_pool()
        token = uuid4().hex
        try:
            async with pool.acquire(timeout=self._timeout) as conn:
                async with conn.transaction(isolation="read_committed"):
                    await conn.execute("SELECT pg_advisory_xact_lock($1)", ADMISSION_LOCK)
                    window = await conn.fetchval(WINDOW)
                    previous = await conn.fetchrow(GET_WINDOW, tenant_id)
                    count = previous["admitted"] if previous and previous["window_id"] == window else 0
                    active = await conn.fetchrow(COUNT_ACTIVE, tenant_id)
                    limits.check(admitted=count, tenant_active=active["tenant"], global_active=active["total"])
                    await conn.execute(UPDATE_WINDOW, tenant_id, window, count + 1)
                    await conn.execute(ADD_ACTIVE, token, tenant_id)
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise StorageUnavailable("Could not acquire request admission.") from None
        return token

    async def release(self, tenant_id: str, token: str) -> None:
        import asyncpg

        pool = self._require_pool()
        try:
            async with pool.acquire(timeout=self._timeout) as conn:
                await conn.execute(RELEASE_ACTIVE, token, tenant_id)
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
            raise StorageUnavailable("Could not release request admission.") from None
