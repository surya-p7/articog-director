# Director V2: reliability baseline

PR 1 preserves V1 templates and existing HTTP and gateway payload schemas.

- Retry malformed or incomplete provider responses within the existing repair budget.
- Do not retry provider refusals or transport errors as schema repairs.
- Remove raw provider responses and schema input values from public error details and repair logs.
- Validate configuration limits and enforce the configured shot-count cap.
- Return plan_invalid for an infeasible runtime/shot-cap combination.

The current provider model specifications are not independently verified. No live generation is performed by these tests. The next milestones are Creative IR and model profiles, dynamic V2 context/templates, compiler correctness, bounded quality control, and real-generation evaluation. Overall deadlines, asset security and persistence remain future work.

Verification: run `ruff check src tests` and `pytest -q` using Python 3.12 and the dev extra. CI runs these on pull requests.

## PR 2: creative contracts and model profiles

The new V2 draft types are opt-in contracts; existing V1 schemas, stored plans, templates,
compiler behavior and API serialization remain unchanged. V2 fields will be wired into
planning and persistence in the next milestone, with explicit conversion tests.

Profiles are keyed by model ID and version. Registration rejects unsupported mode guidance
and duplicate versions. Seedance profiles record current internal compiler conventions only;
they are not official provider guidance or measured performance claims. No capability
changes, agent dependencies or extra LLM calls are introduced.
