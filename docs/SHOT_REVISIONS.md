# Targeted shot revisions (PR 25)

POST /v1/plans/{plan_id}/revise-shot accepts the existing strict ShotPatch contract.
For example:

    {"shot_index": 2, "camera": "Locked medium close-up from eye level"}

The authenticated tenant must own the source V2 plan. An optional Idempotency-Key
uses the existing tenant-wide mutation namespace. A successful response is a new
immutable PromptPlan with HTTP 201. The source is not overwritten. The child metadata
records the immediate revised_from and revised_shot_index, zero new LLM calls and
quality not_reassessed. A subsequent model recompile links to its immediate source
via recompiled_from and clears the revision-specific fields.

Supported edits: description, camera, lighting, composition, motion and temporal
direction. Nested objects replace the corresponding whole field; null means no
change. Duration, asset assignments/bindings, audio/voiceover, continuity state,
constraints and global style remain unchanged. Description asset token sets must
match the original. Compiler validation still applies to all text. Empty patches,
no-op patches, missing shots, V1 sources, over-budget mandatory prompts and
changes that do not affect the compiled prompt are rejected.

The full candidate timeline is compiled deterministically and compared to the
source. Every non-target compiled prompt must be identical, including warnings
and payload. The target's non-prompt execution settings must also be identical.
If compiler drift changes other shots, the revision fails rather than silently
changing them. Old global warnings are retained conservatively and a review
warning is added. No creative or visual quality review is performed, so a change
can still break narrative continuity or contradict preserved text constraints.
Review keyframe briefs and the new prompt before authorizing any generation.

The new plan can produce its own draft project. Existing project records and
jobs are unchanged. No generated clip is reused, replaced, queued or dispatched;
all job records remain blocked. Actual shot regeneration requires verified
Gateway auth, asset ownership, billing, artifact versioning and worker integration.
No database migration: lineage is stored in the existing JSONB plan document.

PR 29 adds [operator-attested local clip inventory and reuse comparison](CLIP_PROVENANCE.md). Actual authorized artifact reuse remains pending.
