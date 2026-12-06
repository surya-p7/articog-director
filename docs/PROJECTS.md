# Durable draft video projects

POST /v1/projects with JSON {"plan_id":"<saved plan ID>"} creates a draft project for
the authenticated tenant. GET /v1/projects/{project_id} retrieves it. Cross-tenant
access returns 404. One project per immutable plan per tenant is the intentional
initial policy; repeated create returns the existing draft with HTTP 201. Recompile
creates a new plan and therefore can create a different draft project. No project
editing, multi-plan revisions, listing or deletion endpoint is included.

The service checks one compiled prompt per ordered shot, matching timeline duration
and target model. The plan remains the source of truth for creative instructions and
payloads. The draft contains ordered shot metadata and a stable initial job identifier
per shot. Job status is always blocked, reason gateway_unverified. There is no submit,
enqueue, polling or state-transition code. The database even rejects other statuses.
This is deliberately not a claim that a plan is provider-ready. Signed URL freshness,
asset ownership, service auth, credits, submission idempotency and live validation
must be resolved before dispatch.

PostgreSQL migration 4 adds projects, project_shots and generation_jobs with composite
tenant foreign keys, unique tenant/plan project and unique initial job per shot. All
three inserts commit together; a concurrent duplicate waits on the unique constraint
and retrieves the existing result. The runtime role needs SELECT and INSERT on these
tables. Stop older workers and apply python -m director.repositories.migrate before
starting updated workers. Existing plans are preserved. A deletion/retention policy
must delete dependent records before parent plans. Memory mode is single-process and
non-durable, but mirrors the create/replay policy and rejects duplicate plan IDs.
Project creation consumes the existing admission limit when enabled. No additional
LLM or Gateway calls occur.

Next: verify actual Gateway repository, then design authorized state transitions and
durable worker claiming/reconciliation. Do not change blocked jobs into queued jobs
until that contract has been implemented and tested.

PR 18 adds a separate [offline lifecycle rehearsal](WORKFLOW_REHEARSAL.md). The persisted
project and job models remain unchanged and blocked; no production execution is enabled.
