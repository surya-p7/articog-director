"""Versioned, explicitly applied PostgreSQL schema.

Migrations are run by an operator, never automatically by an API worker.
"""
from __future__ import annotations

SCHEMA_VERSION = 3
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

VERSION_QUERY = "SELECT version FROM director.schema_version WHERE singleton = true"
