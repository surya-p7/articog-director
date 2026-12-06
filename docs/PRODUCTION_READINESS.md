# Production readiness (Director)

PR 14 repairs the PR 13 usage callback lint failure with a separate callable per attempt.
It adds a pre-JSON ASGI request-body guard (default 128 KiB, 10 seconds), including streamed
bodies, malformed lengths and unsupported content encodings. Compressed request bodies
are rejected. The guard buffers up to the configured limit per request; it does not bound
aggregate ingress memory, HTTP header size, connections, or slow headers. Configure
reverse-proxy body/header/connection limits and deadlines. The guard is not a WAF.
Responses passing through the guard carry no-store, nosniff, DENY and no-referrer;
outer CORS preflights and unhandled ASGI failures may bypass these headers. Enforce
TLS and security headers at the ingress as well.

Production mode now requires PostgreSQL, enabled admission control, tenant API keys
of at least 32 characters, explicit HTTPS CORS origins, HTTPS custom LLM endpoints,
and independent metrics credentials. Duplicate API key entries fail in all environments.
Generate high-entropy secrets, not merely long strings. No change to local/test storage defaults.
The database DSN must be configured to verify TLS in production; this is an operator
requirement, not inferred from its URL. Do not expose Director directly to the browser.
Storage and admission migrations must be applied before starting new workers.

The local Docker API is loopback-bound, read-only with a small tmpfs, dropped Linux
capabilities, no-new-privileges and a PID limit. The image runs as UID 10001 and
disables proxy headers by default; configure trusted proxy addresses explicitly if needed.
Use network policies, memory/CPU limits and a pinned, patched image digest for release.
The dockerignore keeps local secrets and reports out of the build context.

CI adds a runtime dependency pip-audit job (network access to advisory service needed)
and an actual container smoke job with read-only runtime settings. Audit results apply
to the resolved dependencies in that run; no lockfile or OS-image vulnerability scan
is included. Investigate findings and update dependencies before releasing. Do not
treat missing advisories as proof of security.

Release gates:
1. Green lint, unit, PostgreSQL, dependency audit and container smoke checks.
2. Staging database migration, backup/restore and retention/deletion drill.
3. Private TLS ingress, secrets, tenant auth, resource limits and monitoring tested.
4. Run offline load smoke, then approved staging load tests at realistic concurrency
   and with real LLM latency. Offline fake numbers are not production throughput.
5. Verify Gateway source, ownership, authorization, credit/idempotency contracts.
6. Approve a limited live LLM/video budget and evaluate matched results.
7. Deploy canary and verify errors/latency; rollback using compatible schema and config.
No live infrastructure is modified by this PR.

Run the offline smoke:

    python -m director.evaluation.load_smoke --requests 50 --concurrency 5
