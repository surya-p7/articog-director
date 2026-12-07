# Architecture

## Position in the Articog platform

```
Browser ──► Articog Studio (Next.js, Vercel) ──► Articog Director (this service, FastAPI)
                    │                                   │  idea → PromptPlan (LLM + rules)
                    │                                   ▼
                    └──────────────► Articog Gateway ◄── compiled shot jobs (Phase B)
                                      (credits, storage, providers: Seedance / Nano Banana / GPT Image)
```

The gateway executes **one job on one model**. The Director owns everything **above** that: understanding the idea,
planning shots, choosing how assets are used, and writing prompts each model understands.

## Request flow (`POST /v1/plans`)

1. **understand** - LLM → `Brief` (audience, tone, subject, assumptions). Then deterministic `resolve_params`
   picks aspect ratio, resolution, runtime and audio from the request + model capabilities.
2. **plan** - LLM → `TreatmentDraft` (style bible, characters, scenes, shots). Code enforces shot count and
   durations (`fit_durations`) and rejects unknown asset ids; failures are fed back to the LLM (repair loop).
3. **bind_assets** - pure rules: first/last-frame assets pin to the first/last shot, other images become references.
4. **compile** - the model's compiler selects a generation mode (text / image / first+last / reference), applies model
   limits (frame-vs-reference conflicts, reference caps, duration, prompt length), substitutes `@ImageN` tags, and emits
   `{endpoint, gateway_payload}` per shot. Anything degraded is reported in `warnings`.

## Key decisions

| Decision | Why |
|---|---|
| LLM contracts (`*Draft`) separate from stored models | LLM output is untrusted; deterministic code converts it |
| Provider returns raw JSON; one shared validate/repair loop | identical safety for every LLM provider |
| `ModelSpec` + compiler per model | adding Kling/Veo = config + one class, engine untouched |
| Stages in a `Pipeline` | new steps (keyframes, safety, critic) are additive |
| Plans are immutable; `recompile` creates a child plan | cheap model switching, full audit trail |
| Tenant id on every repository call | multi-tenant from day one |
| Versioned prompt templates, version stored on each plan | safe prompt iteration and A/B |
| Composition root in `container.py` | swapping memory → Postgres is a one-line change |
| Fail-closed config (no keys / fake LLM rejected in staging+prod) | no accidental open deployments |

## Roadmap

| Phase | Scope |
|---|---|
| **A (this zip)** | Prompt engine, model registry, compilers, API, offline tests |
| B | Opt-in PostgreSQL plan persistence and explicit SQL migration (PR 10); draft projects/shots/jobs (PR 17); future gateway dispatch with service auth |
| C | Durable workflow (Temporal / Inngest / ARQ+Redis): plan → keyframes → shot jobs → poll → retries → resume |
| D | Keyframe stage (Nano Banana/GPT Image first frames for continuity), per-shot regenerate, stitching (ffmpeg worker), music/VO |
| E | Rate limiting (Redis), usage/credit pre-checks, OpenTelemetry + Sentry, prompt evals and a critic stage |

PR 23 implements a [local silent preview assembler](LOCAL_PREVIEW.md) for trusted clips. Production stitching and audio composition remain pending.

PR 24 adds [read-only V2 keyframe briefs](KEYFRAMES.md); actual image generation, frame conditioning and visual continuity validation remain pending.

PR 25 adds [immutable targeted shot revisions](SHOT_REVISIONS.md); generated clip reuse and real regeneration remain pending.

PR 26 adds optional [audiovisual local preview assembly](LOCAL_PREVIEW.md) with normalized shot audio and inserted silence. Production audio mixing, artifact retrieval and delivery remain pending.

PR 27 adds [local music and narration mixing](LOCAL_PREVIEW.md) with gains, music fades and optional sidechain ducking. Live media orchestration remains blocked.

PR 28 replaces filter-graph sidechain ducking with a bounded PCM gain envelope after PR 27's decoded audio recovery regression failed in CI. No new media integration is enabled.

PR 29 adds [operator-attested local clip inventory and reuse comparison](CLIP_PROVENANCE.md). Actual authorized artifact reuse remains pending.

PR 30 adds a [reproducible synthetic video workflow demo](OFFLINE_VIDEO_DEMO.md) and fixes the PR 29 async test-fixture lint error. Production dispatch is still blocked.

PR 32 adds an opt-in public MuAPI evaluation adapter, not the private Gateway. PR 33 adds [multi-shot pilot workspaces](LIVE_MUAPI_PILOT.md) with per-job approvals, resumable polling and operator-attested local assembly. Customer dispatch remains blocked.

PR 34 adds optional operator-allowlisted HTTPS artifact downloads, local receipts and checked export for the MuAPI pilot. No private Gateway, customer API or production worker is enabled.

PR 35 consolidates the standalone operator evaluation path into [articog-evaluate](EVALUATION_QUICKSTART.md), from an idea through explicitly approved generation and checked final export. No production dispatch is enabled.
