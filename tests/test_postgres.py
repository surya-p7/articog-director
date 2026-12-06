import asyncio
import os
from uuid import uuid4

import pytest

from director.core.config import Settings
from director.core.errors import (
    AdmissionRejected,
    IdempotencyConflict,
    IdempotencyPending,
    PlanConflict,
    StorageUnavailable,
)
from director.domain.execution import AttemptStatus
from director.engine.engine import PromptEngine
from director.llm.fake import FakeLLMClient
from director.models.registry import build_default_registry
from director.prompts.templates import PromptTemplates
from director.repositories.admission import AdmissionLimits
from director.repositories.migrate import migrate
from director.repositories.postgres import PostgresPlanRepository
from director.services.projects import project_from_plan


def test_postgres_settings_require_dsn():
    with pytest.raises(ValueError, match="DIRECTOR_DATABASE_URL"):
        Settings(_env_file=None, storage_backend="postgres")


def test_pool_settings_reject_inverted_bounds():
    with pytest.raises(ValueError, match="pool size"):
        Settings(_env_file=None, database_pool_min=5, database_pool_max=2)


async def test_not_started_storage_is_unavailable(idea_model):
    repo = PostgresPlanRepository(dsn="postgresql://unused", min_size=1, max_size=1, timeout_s=1)
    assert not await repo.ready()
    with pytest.raises(StorageUnavailable):
        await repo.get("tenant", "plan")


async def test_memory_readiness_stays_compatible(client):
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


async def test_postgres_integration(idea_model):
    dsn = os.environ.get("TEST_DIRECTOR_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Explicit disposable PostgreSQL test DSN required")
    import asyncpg

    settings = Settings(_env_file=None, env="test", storage_backend="postgres", database_url=dsn)
    await migrate(settings)
    await migrate(settings)
    tenant = "test_" + uuid4().hex
    other = tenant + "_other"
    repo = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    second = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    try:
        await repo.start()
        assert await repo.ready()
        plans = []
        for version in ("v1", "v2"):
            engine = PromptEngine(
                llm=FakeLLMClient(), templates=PromptTemplates(version), registry=build_default_registry(),
                settings=Settings(_env_file=None, env="test", prompt_version=version),
            )
            request = idea_model.model_copy(update={"target_model": "seedance-2.0"})
            plan = await engine.create_plan(request)
            plans.append(plan)
            await repo.save(tenant, plan)
            assert await repo.get(other, plan.id) is None
            with pytest.raises(PlanConflict):
                await repo.save(tenant, plan)
        await repo.aclose()
        await second.start()
        for plan in plans:
            restored = await second.get(tenant, plan.id)
            assert restored == plan
            assert await second.get(other, plan.id) is None
        await second.save(other, plans[0])
        assert await second.get(other, plans[0].id) == plans[0]
    finally:
        await repo.aclose()
        await second.aclose()
        conn = await asyncpg.connect(dsn)
        try:
            await conn.execute("DELETE FROM director.plans WHERE tenant_id IN ($1, $2)", tenant, other)
        finally:
            await conn.close()


async def test_postgres_idempotency_across_workers(idea_model):
    dsn = os.environ.get("TEST_DIRECTOR_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Explicit disposable PostgreSQL test DSN required")
    import asyncpg

    settings = Settings(_env_file=None, env="test", storage_backend="postgres", database_url=dsn)
    await migrate(settings)
    tenant = "test_" + uuid4().hex
    key, fingerprint = "a" * 64, "b" * 64
    first = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    second = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    try:
        await first.start()
        await second.start()

        async def claim(repo):
            try:
                return await repo.reserve(tenant, key, fingerprint)
            except IdempotencyPending:
                return "pending"

        results = await asyncio.gather(claim(first), claim(second))
        assert results.count(None) == 1
        assert results.count("pending") == 1
        winner = first if results[0] is None else second
        engine = PromptEngine(
            llm=FakeLLMClient(), templates=PromptTemplates("v2"), registry=build_default_registry(),
            settings=Settings(_env_file=None, env="test", prompt_version="v2"),
        )
        plan = await engine.create_plan(idea_model.model_copy(update={"target_model": "seedance-2.0"}))
        await winner.complete(tenant, key, fingerprint, plan)
        await first.aclose()
        await first.start()
        assert await first.reserve(tenant, key, fingerprint) == plan
        assert await second.reserve(tenant, key, fingerprint) == plan
        with pytest.raises(IdempotencyConflict):
            await second.reserve(tenant, key, "c" * 64)
        assert await second.reserve(tenant + "_other", key, fingerprint) is None
        assert await second.get(tenant + "_other", plan.id) is None
    finally:
        await first.aclose()
        await second.aclose()
        conn = await asyncpg.connect(dsn)
        try:
            await conn.execute("DELETE FROM director.idempotency WHERE tenant_id IN ($1, $2)", tenant, tenant + "_other")
            await conn.execute("DELETE FROM director.plans WHERE tenant_id = $1", tenant)
        finally:
            await conn.close()


async def test_postgres_admission_shared_across_workers():
    dsn = os.environ.get("TEST_DIRECTOR_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Explicit disposable PostgreSQL test DSN required")
    import asyncpg

    settings = Settings(_env_file=None, env="test", storage_backend="postgres", database_url=dsn)
    await migrate(settings)
    tenant = "test_" + uuid4().hex
    other = tenant + "_other"
    third = tenant + "_third"
    limits = AdmissionLimits(100, 1, 2)
    first = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    second = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    try:
        await first.start()
        await second.start()

        async def claim(repo):
            try:
                return await repo.admit(tenant, limits)
            except AdmissionRejected as exc:
                assert exc.details["reason"] == "tenant_concurrency_limit"
                return None

        tokens = await asyncio.gather(claim(first), claim(second))
        assert tokens.count(None) == 1
        token = next(t for t in tokens if t is not None)
        other_token = await second.admit(other, limits)
        with pytest.raises(AdmissionRejected) as caught:
            await first.admit(third, limits)
        assert caught.value.details["reason"] == "global_concurrency_limit"
        await first.release(other, token)
        with pytest.raises(AdmissionRejected):
            await second.admit(tenant, limits)
        await first.aclose()
        await first.start()
        with pytest.raises(AdmissionRejected):
            await first.admit(tenant, limits)
        await second.release(tenant, token)
        new_token = await first.admit(third, limits)
        await first.release(third, new_token)
        await second.release(other, other_token)
    finally:
        await first.aclose()
        await second.aclose()
        conn = await asyncpg.connect(dsn)
        try:
            await conn.execute(
                "DELETE FROM director.admission_active WHERE tenant_id = ANY($1::text[])", [tenant, other, third]
            )
            await conn.execute(
                "DELETE FROM director.admission_windows WHERE tenant_id = ANY($1::text[])", [tenant, other, third]
            )
        finally:
            await conn.close()


async def test_postgres_project_atomic_replay_and_restart(idea_model):
    dsn = os.environ.get("TEST_DIRECTOR_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Explicit disposable PostgreSQL test DSN required")
    import asyncpg

    settings = Settings(_env_file=None, env="test", storage_backend="postgres", database_url=dsn)
    await migrate(settings)
    await migrate(settings)
    tenant = "test_" + uuid4().hex
    other = tenant + "_other"
    first = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    second = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    try:
        await first.start()
        await second.start()
        engine = PromptEngine(
            llm=FakeLLMClient(), templates=PromptTemplates("v2"), registry=build_default_registry(),
            settings=Settings(_env_file=None, env="test", prompt_version="v2"),
        )
        plan = await engine.create_plan(idea_model.model_copy(update={"target_model": "seedance-2.0"}))
        await first.save(tenant, plan)
        a, b = await asyncio.gather(
            first.create_project(tenant, project_from_plan(plan)),
            second.create_project(tenant, project_from_plan(plan)),
        )
        assert a == b
        assert len(a.shots) == len(plan.prompts)
        assert await second.get_project(other, a.id) is None
        # Identical plan IDs in distinct tenants produce distinct projects.
        await second.save(other, plan)
        separate = await second.create_project(other, project_from_plan(plan))
        assert separate.id != a.id
        await first.aclose()
        await first.start()
        assert await first.get_project(tenant, a.id) == a
        assert await first.get_project(other, separate.id) == separate
        assert await first.create_project(tenant, project_from_plan(plan)) == a
        conn = await asyncpg.connect(dsn)
        try:
            counts = await conn.fetchrow(
                """SELECT
                    (SELECT count(*) FROM director.projects WHERE tenant_id = $1) AS projects,
                    (SELECT count(*) FROM director.project_shots WHERE tenant_id = $1) AS shots,
                    (SELECT count(*) FROM director.generation_jobs WHERE tenant_id = $1) AS jobs""",
                tenant,
            )
            assert counts["projects"] == 1
            assert counts["shots"] == counts["jobs"] == len(a.shots)
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute("UPDATE director.generation_jobs SET status = 'queued' WHERE tenant_id = $1", tenant)
        finally:
            await conn.close()
    finally:
        await first.aclose()
        await second.aclose()
        conn = await asyncpg.connect(dsn)
        try:
            for table in ("generation_jobs", "project_shots", "projects", "plans"):
                await conn.execute(f"DELETE FROM director.{table} WHERE tenant_id IN ($1, $2)", tenant, other)
        finally:
            await conn.close()


async def test_postgres_rehearsal_journal_restart_and_fencing(idea_model):
    dsn = os.environ.get("TEST_DIRECTOR_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Explicit disposable PostgreSQL test DSN required")
    import asyncpg

    settings = Settings(_env_file=None, env="test", storage_backend="postgres", database_url=dsn)
    await migrate(settings)
    tenant = "test_" + uuid4().hex
    other = tenant + "_other"
    first = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    second = PostgresPlanRepository(dsn=dsn, min_size=1, max_size=2, timeout_s=5)
    try:
        await first.start()
        await second.start()
        engine = PromptEngine(
            llm=FakeLLMClient(), templates=PromptTemplates("v2"), registry=build_default_registry(),
            settings=Settings(_env_file=None, env="test", prompt_version="v2"),
        )
        plan = await engine.create_plan(idea_model.model_copy(update={"target_model": "seedance-2.0"}))
        await first.save(tenant, plan)
        project = await first.create_project(tenant, project_from_plan(plan))
        job_id = project.shots[0].job.id
        a, b = await asyncio.gather(
            first.init_rehearsal_attempt(tenant, job_id), second.init_rehearsal_attempt(tenant, job_id),
        )
        assert a == b and a.status == AttemptStatus.READY
        assert await first.init_rehearsal_attempt(other, job_id) is None
        claimed = a.claim()
        assert not await second.cas_rehearsal_attempt(other, a, claimed)
        results = await asyncio.gather(
            first.cas_rehearsal_attempt(tenant, a, claimed), second.cas_rehearsal_attempt(tenant, a, claimed),
        )
        assert results.count(True) == 1
        await first.aclose()
        await first.start()
        assert await first.get_rehearsal_attempt(tenant, job_id) == claimed
        assert not await first.cas_rehearsal_attempt(tenant, a, claimed)
        unknown = claimed.uncertain()
        assert await first.cas_rehearsal_attempt(tenant, claimed, unknown)
        assert not await second.cas_rehearsal_attempt(tenant, claimed, claimed.accepted("late_receipt"))
        assert await second.init_rehearsal_attempt(tenant, job_id) == unknown
        assert await first.get_rehearsal_attempt(other, job_id) is None
        assert await second.get_project(tenant, project.id) == project
    finally:
        await first.aclose()
        await second.aclose()
        conn = await asyncpg.connect(dsn)
        try:
            for table in ("rehearsal_attempts", "generation_jobs", "project_shots", "projects", "plans"):
                await conn.execute(f"DELETE FROM director.{table} WHERE tenant_id = $1", tenant)
        finally:
            await conn.close()
