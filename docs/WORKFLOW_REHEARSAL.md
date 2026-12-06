# Offline generation lifecycle rehearsal (PR 18)

Gateway source is still unavailable. This milestone is a contract-independent
simulation, not a live integration or a durable worker. It uses the actual V2
fake-provider plan engine and project service to create a draft, then a separate
in-memory journal and scripted simulator to exercise proposed attempt states.
No network, customer assets, provider credentials, or billing are required.

Run:

    python -m director.evaluation.workflow_rehearsal --scenario success
    python -m director.evaluation.workflow_rehearsal --scenario lost_receipt
    python -m director.evaluation.workflow_rehearsal --scenario interrupted
    python -m director.evaluation.workflow_rehearsal --scenario poll_error
    python -m director.evaluation.workflow_rehearsal --scenario provider_failed

The JSON reports simulated submissions, polls, ordered states, duplicates, and
whether the original project's jobs remain blocked. Artifact identifiers are
synthetic strings, not video files. No throughput or creative quality claim.

Proposed state machine:
- ready -> submitting: compare-and-swap claim before simulated submission.
- submitting -> submitted: save a valid receipt.
- submitting -> unknown: lost receipt or confirmed stopped worker.
- submitted -> submitted: pending or transient read failure.
- submitted -> succeeded / failed: matching receipt and terminal observation.
- unknown, succeeded and failed cannot automatically resubmit.
The rehearsal stops at the first failed or unresolved shot and leaves later shots
untouched. The four-step limit is a simulation bound, not a production polling policy.

The journal is process-local, scoped to one simulated project. CAS demonstrates
stale-update rejection but not database durability or multi-process fencing.
Recovery is only simulated after the worker has stopped; never infer that from
elapsed time alone. Production needs a tenant-scoped durable attempt journal,
atomic claim and receipt persistence, bounded leases/polling, reconciliation
against authoritative Gateway records, credit authorization, fresh authorized
assets and verified service authentication. A timeout does not prove remote work
stopped. No real adapter, background worker or HTTP endpoint is registered.
The existing schema v4 blocked-only job constraints are unchanged.

Before building live dispatch, obtain the actual Gateway source and verify its
contracts as specified in PROVIDER_CONTRACT_AUDIT.md. Then run approved staging
tests for duplicate requests, lost receipts, billing, terminal states and asset
ownership. The simulator's state names are internal proposals, not Gateway wire
status names.

## PR 19: durable rehearsal journal

The internal repository can now initialize, read and compare-and-swap a rehearsal
attempt for an existing tenant-owned blocked job. A separate rehearsal_attempts
table records revision, state and synthetic identifiers; the production job table
is unchanged. Initialization cannot reset an existing attempt. Conditional updates
match the entire previous state and reject invalid transitions. The existing CLI
still uses its process-local simulator; database integration tests exercise the new
repository across two pools and restart, including uncertain-state fencing.

Apply schema 5 with old workers stopped. In production grant SELECT only for
readiness; do not grant INSERT/UPDATE on this rehearsal-only table. A disposable
integration-test database uses its test role. No HTTP endpoint, live worker,
real receipt, asset fetch or Gateway call is introduced. Delete rehearsal rows
before deleting their parent jobs during an authorized retention operation.
The table is not a final live attempt schema or billing ledger. Gateway source,
service identity, credit authorization and reconciliation semantics remain prerequisites.
