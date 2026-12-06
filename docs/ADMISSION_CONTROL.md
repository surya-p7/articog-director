# Admission control

Opt-in authenticated plan mutation limits, including create, recompile and idempotent
replays. GET endpoints and invalid/unauthed requests are not covered: use ingress limits
for HTTP traffic, body sizes and authentication abuse.

    DIRECTOR_ADMISSION_ENABLED=true
    DIRECTOR_TENANT_REQUESTS_PER_MINUTE=20
    DIRECTOR_TENANT_CONCURRENCY=2
    DIRECTOR_GLOBAL_CONCURRENCY=16

Defaults are illustrative, not measured capacity. Memory enforcement is process-local.
PostgreSQL uses a short advisory transaction lock, one fixed-minute counter per tenant
and active reservation rows. All workers must have identical limits and enable the feature;
mixed configuration bypasses the intended global policy. The rate window uses database
time (monotonic clock in memory), not client time. Fixed windows allow boundary bursts.
Every admitted mutation counts, including idempotent replay, invalid key, conflict and
failed processing. Rejected admissions do not increment counters or reserve idempotency
keys. A 429 admission_rejected includes a reason and Retry-After (60 seconds for rate,
2 seconds for concurrency; these are conservative retry hints, not guarantees).
Use bounded backoff and reuse the original key and request.

No DB connection or lock is held during LLM processing. Completion/error/cancellation
normally releases the active row in a finally block. On worker crash, lost DB commit
acknowledgement, or release failure, a slot can remain occupied. Deliberately no automatic
lease expiry: an expired local deadline does not establish that remote work stopped.
For recovery, stop ALL admission-enabled workers, reconcile in-flight operations and
provider outcomes, then have an authorized operator inspect director.admission_active
and delete only confirmed orphan rows. Never clear active rows during live work.
No automated recovery or financial quota is claimed.

Upgrade schema 2 to 3 before new workers start (python -m director.repositories.migrate).
Runtime database role needs SELECT/INSERT/UPDATE on director.admission_windows and
SELECT/INSERT/DELETE on director.admission_active. Use the same dedicated database for
all workers. The global lock serializes admission decisions, not LLM execution; benchmark
DB contention before scaling. Counters persist one row per tenant; retention/cleanup is
an operator policy. The feature is off by default. No Redis or new dependency is needed.
