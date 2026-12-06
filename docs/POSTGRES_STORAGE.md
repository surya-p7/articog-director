# PostgreSQL persistence (Phase B foundation)

Memory remains the default for compatibility and offline development. For a durable
deployment, use PostgreSQL and run the explicit migration once before starting workers.

## Local setup

Install `pip install -e ".[dev,postgres]"`. Start the optional local database with
`docker compose --profile infra up -d postgres`. Configure .env:

    DIRECTOR_STORAGE_BACKEND=postgres
    DIRECTOR_DATABASE_URL=postgresql://director:director@localhost:5432/director

For the API container use host `postgres` instead of `localhost`. The example credentials
are for local development only. Run:

    python -m director.repositories.migrate
    uvicorn director.main:app --host 127.0.0.1 --port 8000

For Docker, run the migration using the API image and environment before starting the API:

    docker compose run --rm api python -m director.repositories.migrate

The operator migration is transactional and protected by a PostgreSQL advisory transaction
lock. Re-running schema version 1 is harmless. Unknown schema versions fail closed.
Do not run migrations implicitly during worker startup. No destructive downgrade is provided.

## Storage semantics and isolation

Plans are immutable JSONB documents with a composite (tenant_id, plan_id) primary key.
All queries use parameterized SQL and require tenant ID, supplied by the existing
authenticated service layer. Recompile saves a child plan. PostgreSQL rejects duplicate
IDs within a tenant instead of overwriting; a different tenant can use the same ID.
V1 and V2 payloads retain their existing API shapes. Database access is bounded by a
per-process pool and timeouts. /healthz checks process liveness; /readyz checks the
schema version and readability of the plans table, and returns 503 if unavailable.
Startup refuses an uninitialized or incompatible database. No migration of ephemeral
in-memory plans is attempted.

This is application-level tenant isolation, not database row-level security. Use a
dedicated runtime DB role with USAGE on schema director, SELECT on schema_version,
and SELECT/INSERT on plans. Use a separate operator/DDL role for migrations in production;
configure the appropriate DSN for each process. Require TLS, managed secret handling,
encryption/backups, restricted network access, and a deletion/retention policy. Stored
plans can include proprietary text, image observations and signed URLs. Never log or
publish database contents. Pool maximum is per worker, not a global connection cap.

## Test coverage

Unit tests require no database. CI starts a disposable PostgreSQL 16 service and sets
TEST_DIRECTOR_POSTGRES_DSN; the integration test checks migration repeatability,
restart persistence, V1/V2 round trips, duplicate-ID handling and cross-tenant isolation.
Outside CI, that test skips unless an explicit disposable test DSN is provided. Do not
point tests at a production database. Tests insert randomly named tenant records and
remove them when complete.

Request idempotency, distributed concurrency/rate limits, job storage, service-to-service
Gateway authentication, RLS, backup/restore drills and production deployment remain separate
milestones. No actual production database or Gateway was accessed.

## Schema version 2

PR 11 adds request reservations. See [idempotency](IDEMPOTENCY.md) for migration, runtime grants, replay and failure semantics. Stop older workers before applying the migration. Existing plans are preserved.

## Schema version 3

PR 12 adds admission tables. Apply the migration with old workers stopped. See [admission control](ADMISSION_CONTROL.md) for activation, runtime grants and crash recovery.

## Schema version 4

PR 17 adds draft project, shot and blocked job tables. Stop older workers, apply the explicit migration, and grant the runtime role SELECT/INSERT on the three new tables. See [projects](PROJECTS.md).

## Schema version 5

PR 19 adds a separate rehearsal-only attempt journal. Stop older workers and apply the migration. Production API role needs SELECT for readiness only; do not grant write access to the rehearsal table in production. See [workflow rehearsal](WORKFLOW_REHEARSAL.md). Existing jobs remain blocked.
