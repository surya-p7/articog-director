"""Versioned, explicitly applied PostgreSQL schema.

Migrations are run by an operator, never automatically by an API worker.
"""
from __future__ import annotations

SCHEMA_VERSION = 1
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

VERSION_QUERY = "SELECT version FROM director.schema_version WHERE singleton = true"
