# Director V2: reliability baseline

PR 1 preserves V1 templates and existing HTTP and gateway payload schemas.

- Retry malformed or incomplete provider responses within the existing repair budget.
- Do not retry provider refusals or transport errors as schema repairs.
- Remove raw provider responses and schema input values from public error details and repair logs.
- Validate configuration limits and enforce the configured shot-count cap.
- Return plan_invalid for an infeasible runtime/shot-cap combination.

The current provider model specifications are not independently verified. No live generation is performed by these tests. The next milestones are Creative IR and model profiles, dynamic V2 context/templates, compiler correctness, bounded quality control, and real-generation evaluation. Overall deadlines, asset security and persistence remain future work.

Verification: run `ruff check src tests` and `pytest -q` using Python 3.12 and the dev extra. CI runs these on pull requests.
