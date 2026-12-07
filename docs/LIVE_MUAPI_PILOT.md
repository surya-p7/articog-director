# Live media evaluation through MuAPI (PR 32)

This is an opt-in operator-only path for evaluating Director's **real media
outputs**, not a replacement for Articog's private Gateway or a production
customer API. The public Studio repository is readable at revision
ab1eed293bcea392f409c19fd0eea9f515765028 (articogmedia/articog-studio):
src/lib/muapi.js submits to api.muapi.ai with x-api-key and polls predictions.
Its public provider integration is not proof of private Articog billing or
workspace authorization. Director has no Studio write access or private Gateway
source access.

Public MuAPI API evidence consulted 2026-12-07:
- https://muapi.ai/playground/nano-banana/api
- https://muapi.ai/playground/seedance-2.5-text-to-video/api
- https://muapi.ai/playground/seedance-2.5-image-to-video/api

Use a saved asset-free V2 plan targeting Seedance 2.5 at 480p, 720p or 1080p.
For a first trial choose one 4–15 second shot. Generate the plan through the
existing live LLM API (configure provider/model/key and prompt_version=v2).
Save its response privately as plan.json. A fake plan is also accepted but
does not evaluate real LLM quality. Image prompt preparation uses the opening
moment, subject, setting, style, composition, lighting, character descriptions
and required constraints. Review the exact prepared request before authorizing
a paid submission. This is a deliberately narrow still-frame compiler, not
a fully model-specific image quality system.

Prepare an opening image without a network call:

    python -m director.evaluation.muapi_pilot prepare --plan plan.json --shot 1 --kind image --job-dir ./pilot-image

Set DIRECTOR_MUAPI_API_KEY in the process environment from a private secret
store (do not commit it or paste it into logs). Check current pricing and
available balance at MuAPI. The following operation authorizes **one** paid
submission, by passing the exact digest printed during prepare:

    python -m director.evaluation.muapi_pilot submit --job-dir ./pilot-image --approve-job-sha256 <printed-digest>

Read the result (one GET per invocation; repeat only the poll command while
pending):

    python -m director.evaluation.muapi_pilot poll --job-dir ./pilot-image

On completion the private result.json contains the output URL; it is not
printed by poll. To prepare video conditioned on that opening image:

    python -m director.evaluation.muapi_pilot prepare --plan plan.json --shot 1 --kind image-to-video --image-job ./pilot-image --job-dir ./pilot-video

Review and approve the second job separately using its new digest. Then poll
the video job in the same way. Alternatively choose --kind video without
--image-job for text-to-video. Image-to-video preserves the saved compiled
text-to-video prompt and adds the generated opening image; this is an evaluation
variant, not a full recompile for conditioning. No automatic visual acceptance
or continuity validation. The published video parameter tables do not
consistently expose generate_audio; the pilot sends only documented fields
and uses provider-default audio. Plans explicitly disabling audio are rejected.
The existing registry limits are not expanded.

The exclusive claim file is fsynced before a POST. No automatic submission
retry, including when the receipt is missing or the outcome is uncertain.
Do not delete claims or create another job directory to retry an uncertain
submission. Reconcile in the provider console. The local journal is not a
distributed idempotency service and cannot guarantee exactly-once provider
execution or dollar limits. Each approved directory permits one POST;
charges depend on provider pricing. Keep all files in private trusted
directories. Signed output URLs may expire; manually download approved
artifacts from the provider and place them in the existing local clip layout
for assembly. No automatic arbitrary-URL fetching, tenant storage, credits
or live customer worker is introduced. Result parsing accepts only one HTTPS
URL in the documented outputs/output list; other schemas fail closed.

Tests use HTTPX MockTransport. No paid provider request was made by this PR.
Actual provider success, output format, latency and cost remain unverified
until an operator runs an approved live experiment. Articog's Gateway auth,
billing, asset retrieval, job orchestration and Studio deployment are still
separate integration gates. No database migration or changes to blocked
customer generation jobs.
