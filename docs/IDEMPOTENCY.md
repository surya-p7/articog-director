# Request idempotency

Optional Idempotency-Key on POST /v1/plans and POST /v1/plans/{id}/recompile.
Use a random UUID per intended operation; 1–128 ASCII letters, digits, dot,
underscore, tilde or hyphen. Reuse the exact key and request after a lost response.
A new intended operation needs a new key. The key namespace is per authenticated
tenant across both endpoints. The stored SHA-256 fingerprint covers operation
and validated body (including asset URLs, source plan ID for recompile); changed
signed URLs count as a different request. No raw key or request body is stored in
the reservation table. The normal plan payload is still stored.

- First request reserves a key before LLM execution.
- Completed identical retries return the same plan and HTTP 201; no extra LLM call.
- Different input with the same key returns 409 idempotency_conflict.
- Pending duplicate returns 409 idempotency_pending; retry with bounded backoff
  and the same key. Pending can also mean an uncertain result after worker crash.
- Failed request returns its original error on the initial attempt; later retries
  return 409 idempotency_failed. Review the outcome before explicitly choosing
  a new key. Do not auto-generate new keys for failed/pending operations.
- Requests without a key retain the original behavior.

PostgreSQL schema version 2 adds a tenant-scoped reservation table with a composite
foreign key to plans. Apply python -m director.repositories.migrate before deploying
new workers. This upgrades version 1 without replacing stored plans. Stop old workers
during schema upgrade and deploy together; older code rejects the newer schema on
startup but running older workers are not fenced. The runtime role needs SELECT,
INSERT and UPDATE on director.idempotency in addition to existing permissions.

Plan insert and reservation completion are atomic. No DB connection is held during
LLM execution. A crash or cancellation can leave a pending reservation indefinitely.
No automatic expiration or takeover is implemented: doing so could repeat a billable
provider call whose outcome is unknown. Operators must reconcile the provider outcome
before any manual recovery; never blindly delete reservations. Retention and cleanup
must preserve the agreed client retry horizon. Memory backend is single-process only,
loses reservations on restart, and is not suitable for cross-worker deduplication.

This prevents duplicate application executions for the same retained key, not
exactly-once provider billing. Different keys, SDK retries, provider-side retries,
or crashes before durable reservation acknowledgement may affect outcomes. No Gateway
idempotency or video dispatch is introduced.

PR 25 extends the same optional idempotency header and tenant-wide key namespace to POST /v1/plans/{id}/revise-shot. The fingerprint includes the source plan ID and validated shot patch. All existing replay, conflict and failure rules apply.
