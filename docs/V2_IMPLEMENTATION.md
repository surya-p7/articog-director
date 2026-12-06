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

## PR 3: opt-in V2 planning

Set DIRECTOR_PROMPT_VERSION=v2 to activate the new two-call workflow. V1 remains the
default. The strategist classifies content; deterministic context selection supplies one
playbook, registered capabilities and the pinned model profile to the planner. Original
request data is passed to both stages, without asset URLs. No vision inspection occurs.

V2 creative fields are retained in stored plan subclasses and serialized through the
existing PromptPlan contract. Recompile preserves original planning provenance. The
legacy compiler is still used; V2 instructions therefore keep essential visible direction
in the existing shot description and camera fields. Direct structured segment compilation,
asset fidelity checks, prompt budgets and stronger recompile validation are PR 4 scope.

## PR 4: structured compilation and correctness

V2 consumes structured creative direction and required shot constraints directly. Its prompt
budget retains whole mandatory segments or rejects the plan; optional segments may be omitted
with a warning. Product/character/logo image references and boundary frames are strict;
unsupported conditioning fails instead of silently converting to text. Optional references
can degrade with warnings. A last frame requires a first frame on the same shot; automatic
keyframe synthesis is not implemented. The default Seedance 2.5 registry has no reference
mode: choose a compatible model or an explicit first-frame image request. No new provider
capabilities are asserted. Seedance payload validation checks the internal gateway contract,
not a live provider API. Recompile rejects incompatible timeline lengths without LLM calls.
V1 compilation retains its legacy degradation policy. Brief-level must_include requirements
are assigned to shots by the planner; semantic completeness is not proven by deterministic
checks. Real generation evaluation and the creative critic remain pending.

## PR 5: bounded quality review and execution budgets

V2 quality review is opt-in: DIRECTOR_QUALITY_REVIEW=off (default), auto (asset requests,
four or more shots, or compiler warnings), or always. A critic reviews the compiled prompts
against original intent; at most one batch of three shot patches is permitted, then compilation
and one final review. Repairs cannot change duration, bindings, indices, continuity, constraints,
or audio fields. Failed review/repair stops the plan rather than returning an accepted label.
No new generation calls or agent framework. Critic acceptance is a model opinion, not actual
video quality. Asset inspection is deferred pending secure asset retrieval and multimodal support.

A per-request deadline (default 180s) and shared logical LLM call/output-allowance budgets
(default 12 calls/48000 requested output tokens) apply to V1 and V2 planning including schema
retries. V2 metadata records logical calls by stage and requested output allowances, not actual
billed tokens, input tokens, SDK transport retries or financial cost. Recompile uses zero LLM
calls and marks quality not reassessed. No paid evaluations were performed.

## PR 6: evaluation foundation

See evaluation/README.md. The synthetic 100-case dataset and offline/live-LLM runner support
raw, generic, V1 and V2 arms, technical checks, latency and call accounting. Live LLM use
requires explicit opt-in and a case cap. Comparable single-clip text-to-video manifests are
exported for manual experiments only; no automated paid video dispatch. Human outcome
validation and cost summaries are separate from prompt checks. No empirical quality claims.

## PR 8: live evaluation readiness

Capture usage reported by OpenAI-compatible and Anthropic responses, including invalid
responses when the provider reports usage. Benchmark reports distinguish reported tokens
from requested allowances and missing usage. Require explicit conservative live-run caps,
disable SDK retries for live experiments, and reserve the output path before paid calls.
Export randomized V1/V2 prompt-review tasks with a separate key. No paid calls performed;
Gateway integration remains blocked on access and contract verification.

## PR 9: multimodal asset intelligence foundation

The opt-in inspection stage accepts image bytes only through an injected AssetResolver
authorized by tenant and asset ID. It checks the canonical URL against the request asset,
rejects mismatches, limits four images, 5 MiB per image and 16 million pixels, rejects
animation, and re-encodes a bounded 1024px PNG without original metadata. No URL retrieval
or raw image persistence is implemented. OpenAI-compatible and Anthropic adapters send
inline image blocks; the stage shares existing LLM and deadline budgets. V2 observations
are passed as uncertain data to later stages and retained as metadata, not verified facts.
The actual storage resolver, consent/retention policy, production vision-model validation
and live experiments remain prerequisites. Default off; no paid calls.
