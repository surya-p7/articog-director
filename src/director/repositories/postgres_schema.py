"""Versioned, explicitly applied PostgreSQL schema.

Migrations are run by an operator, never automatically by an API worker.
"""
from __future__ import annotations

SCHEMA_VERSION = 5
MIGRATION_LOCK = 914287301

CREATE_SCHEMA = """
CREATE SCHEMA IF NOT EXISTS director;
CREATE TABLE IF NOT EXISTS director.schema_version (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    version integer NOT NULL CHECK (version > 0)
);
"""

MIGRATION_1 = """
CREATE TABLE director.plans (
    tenant_id text NOT NULL,
    plan_id text NOT NULL,
    created_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (tenant_id, plan_id),
    CHECK (payload ? 'id' AND payload->>'id' = plan_id)
);
CREATE INDEX director_plans_tenant_created_idx
    ON director.plans (tenant_id, created_at DESC);
INSERT INTO director.schema_version (singleton, version) VALUES (true, 1);
"""

MIGRATION_2 = """
CREATE TABLE director.idempotency (
    tenant_id text NOT NULL,
    key_hash text NOT NULL CHECK (length(key_hash) = 64),
    fingerprint text NOT NULL CHECK (length(fingerprint) = 64),
    status text NOT NULL CHECK (status IN ('pending', 'completed', 'failed')),
    plan_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, key_hash),
    FOREIGN KEY (tenant_id, plan_id) REFERENCES director.plans (tenant_id, plan_id),
    CHECK ((status = 'completed') = (plan_id IS NOT NULL))
);
UPDATE director.schema_version SET version = 2 WHERE singleton = true;
"""

MIGRATION_3 = """
CREATE TABLE director.admission_windows (
    tenant_id text PRIMARY KEY,
    window_id bigint NOT NULL,
    admitted integer NOT NULL CHECK (admitted >= 0)
);
CREATE TABLE director.admission_active (
    token text PRIMARY KEY,
    tenant_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX director_admission_active_tenant_idx ON director.admission_active (tenant_id);
UPDATE director.schema_version SET version = 3 WHERE singleton = true;
"""

MIGRATION_4 = """
CREATE TABLE director.projects (
    tenant_id text NOT NULL,
    project_id text NOT NULL,
    plan_id text NOT NULL,
    created_at timestamptz NOT NULL,
    status text NOT NULL CHECK (status = 'draft'),
    duration_seconds integer NOT NULL CHECK (duration_seconds BETWEEN 1 AND 120),
    PRIMARY KEY (tenant_id, project_id),
    UNIQUE (tenant_id, plan_id),
    FOREIGN KEY (tenant_id, plan_id) REFERENCES director.plans (tenant_id, plan_id)
);
CREATE TABLE director.project_shots (
    tenant_id text NOT NULL,
    project_id text NOT NULL,
    shot_index integer NOT NULL CHECK (shot_index > 0),
    scene_index integer NOT NULL CHECK (scene_index > 0),
    duration_seconds integer NOT NULL CHECK (duration_seconds BETWEEN 1 AND 120),
    model_id text NOT NULL,
    PRIMARY KEY (tenant_id, project_id, shot_index),
    FOREIGN KEY (tenant_id, project_id) REFERENCES director.projects (tenant_id, project_id)
);
CREATE TABLE director.generation_jobs (
    tenant_id text NOT NULL,
    job_id text NOT NULL,
    project_id text NOT NULL,
    shot_index integer NOT NULL,
    status text NOT NULL CHECK (status = 'blocked'),
    blocked_reason text NOT NULL CHECK (blocked_reason = 'gateway_unverified'),
    PRIMARY KEY (tenant_id, job_id),
    UNIQUE (tenant_id, project_id, shot_index),
    FOREIGN KEY (tenant_id, project_id, shot_index)
        REFERENCES director.project_shots (tenant_id, project_id, shot_index)
);
UPDATE director.schema_version SET version = 4 WHERE singleton = true;
"""

MIGRATION_5 = """
CREATE TABLE director.rehearsal_attempts (
    tenant_id text NOT NULL,
    job_id text NOT NULL,
    status text NOT NULL DEFAULT 'ready',
    revision integer NOT NULL DEFAULT 0,
    remote_id text,
    artifact_id text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, job_id),
    FOREIGN KEY (tenant_id, job_id) REFERENCES director.generation_jobs (tenant_id, job_id),
    CHECK (remote_id IS NULL OR length(btrim(remote_id)) BETWEEN 1 AND 256),
    CHECK (artifact_id IS NULL OR length(btrim(artifact_id)) BETWEEN 1 AND 256),
    CHECK (
        (status = 'ready' AND revision = 0 AND remote_id IS NULL AND artifact_id IS NULL)
        OR (status = 'submitting' AND revision = 1 AND remote_id IS NULL AND artifact_id IS NULL)
        OR (status = 'unknown' AND revision = 2 AND remote_id IS NULL AND artifact_id IS NULL)
        OR (status = 'submitted' AND revision = 2 AND remote_id IS NOT NULL AND artifact_id IS NULL)
        OR (status = 'failed' AND revision = 3 AND remote_id IS NOT NULL AND artifact_id IS NULL)
        OR (status = 'succeeded' AND revision = 3 AND remote_id IS NOT NULL AND artifact_id IS NOT NULL)
    )
);
UPDATE director.schema_version SET version = 5 WHERE singleton = true;
"""

VERSION_QUERY = "SELECT version FROM director.schema_version WHERE singleton = true"
