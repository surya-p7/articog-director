# Articog Director

The prompt engine and orchestration service behind Articog's idea-to-video module.

A client submits a **high-level idea** plus optional visual assets (product shots, characters, logos, first/last frames). Articog Director transforms that input into a validated, **shot-by-shot `PromptPlan`** and compiles every shot into a **model-specific prompt and gateway payload** ready for the Articog Gateway (`Seedance`, and future video models).

```text
idea + assets ──► understand ──► plan ──► bind_assets ──► compile ──► PromptPlan
                  (LLM→Brief)   (LLM→Treatment)  (rules)    (per-model compiler)
```

Director implements the prompt engine, V2 creative planning, durable plan/project storage, keyframe briefs, targeted revisions and offline media tools. Customer provider dispatch and production media orchestration remain disabled. An explicit operator-only [live MuAPI evaluation pilot](docs/LIVE_MUAPI_PILOT.md) prepares and submits individual image/video experiments with an operator's own account. Start with the [standalone evaluation quickstart](docs/EVALUATION_QUICKSTART.md) and the `articog-evaluate` CLI. See [architecture](docs/ARCHITECTURE.md), [Studio reference client](docs/STUDIO_INTEGRATION.md), [offline video demo](docs/OFFLINE_VIDEO_DEMO.md), [Gateway contract audit](docs/PROVIDER_CONTRACT_AUDIT.md) and [production release gates](docs/PRODUCTION_READINESS.md).

---

## Table of Contents

1. [Platform Position & Architecture](#platform-position--architecture)
2. [End-to-End Pipeline & Workflow](#end-to-end-pipeline--workflow)
3. [Prompt Templates & Prompt Building](#prompt-templates--prompt-building)
4. [LLM Providers & Structured-Output Repair Loop](#llm-providers--structured-output-repair-loop)
5. [Supported Video Models & Gateway Payloads](#supported-video-models--gateway-payloads)
6. [API Reference, Auth & Error Envelope](#api-reference-auth--error-envelope)
7. [Configuration (`DIRECTOR_*` Environment Variables)](#configuration-director_-environment-variables)
8. [Quick Start & Verification](#quick-start--verification)
9. [Project Layout & Extensibility](#project-layout--extensibility)
10. [Pre-Launch Checklist & Roadmap](#pre-launch-checklist--roadmap)

---

## Platform Position & Architecture

```text
Browser ──► Articog Studio (Next.js, Vercel) ──► Articog Director (this FastAPI service)
                    │                                   │  idea + assets ──► PromptPlan
                    │                                   ▼
                    └──────────────► Articog Gateway ◄── compiled shot jobs (Phase B+)
                                      (credits, storage, providers: Seedance / Nano Banana / GPT Image)
```

*(Note: Articog Studio and Articog Gateway live in separate repositories. This service owns everything above single-job execution: creative understanding, shot planning, duration math, asset binding, and model-specific prompt compilation.)*

### Layering Rules

Dependencies strictly point inward (`api -> services -> engine -> (models, llm, domain)`):

* **`api/`**: HTTP routing, `X-API-Key` auth, `X-Request-ID` middleware, and unified `DomainError` JSON envelope. Routes contain zero business logic and only call `container.plans` (`PlanService`) or `container.registry`.
* **`services/`**: Application layer (`PlanService`) orchestrating `PromptEngine` and `PlanRepository` with tenant scoping.
* **`engine/`**: `Pipeline` runner, `PipelineContext`, the 4 stages (`understand`, `plan`, `bind_assets`, `compile`), and deterministic parameter/duration helpers.
* **`models/`**: `ModelSpec` capability definitions, `ModelRegistry`, `BaseVideoCompiler`, and per-model compilers (`SeedanceCompiler`).
* **`llm/`**: `LLMClient` protocol, provider-agnostic `generate_structured` validation/repair loop, and provider implementations (`FakeLLMClient`, `AnthropicClient`, `OpenAIClient` supporting OpenAI + OpenRouter + custom `base_url`).
* **`prompts/`**: Versioned Jinja2 Markdown templates (`templates/v1/*.md`).
* **`domain/`**: Pure Pydantic models and enums (`IdeaRequest`, `*Draft` LLM contracts, `PromptPlan`). Imports nothing from other layers.
* **`repositories/`**: `PlanRepository` protocol + `InMemoryPlanRepository` (tenant-isolated in-memory store) + optional PostgreSQL JSONB persistence.
* **`integrations/`**: `GatewayClient` protocol + `HttpGatewayClient` (scaffolded for Phase B job dispatch).
* **`container.py`**: Composition root—the only place concrete implementations are selected and wired.

---

## End-to-End Pipeline & Workflow

### 1. Full Plan Creation (`POST /v1/plans`)

1. **Request context & auth** (`RequestContextMiddleware` + `get_principal`):
   * Honors a safe inbound `X-Request-ID` or generates a UUID4 hex, binds it into `request_id_var` for structured JSON logs, and echoes `X-Request-ID` on the response.
   * Validates `X-API-Key` against `DIRECTOR_API_KEYS` in constant time (`secrets.compare_digest`) to resolve `Principal(tenant_id=...)` (defaults to `tenant_id="local"` in `local`/`test` when keys are unset).
2. **Strict request validation** (`IdeaRequest` with `extra="forbid"`):
   * Rejects unknown fields, validates `idea` (`3–4000` chars), `duration_seconds` (`2–120`), up to `14` `Asset` entries with unique IDs (`^[A-Za-z0-9_-]{1,40}$`), `target_model`, `platform`, `aspect_ratio`, `resolution`, `generate_audio`, `style_hint`, and `language`.
3. **Engine initialization** (`PromptEngine.create_plan`):
   * Looks up `ModelSpec` in `ModelRegistry` (raises `UnsupportedModel` 400 if unknown) and creates a `PipelineContext`.
   * Runs the 4 stages sequentially via `Pipeline.run()`, timing each stage (`timings_ms`) and wrapping unexpected crashes as `StageFailed` (500).

#### Stage 1: `understand` ([src/director/engine/stages/understand.py](src/director/engine/stages/understand.py))
* **LLM call**: Renders `understand.system.md` + `understand.user.md` (`temperature=0.4`, `max_tokens=2000`) and validates output into `Brief` (goal, audience, tone, key message, subject, setting, must_include, must_avoid, assumptions, `suggested_duration_seconds`).
* **Deterministic parameter resolution** (`resolve_params` in [src/director/engine/params.py](src/director/engine/params.py)):
  * **Aspect ratio**: `request.aspect_ratio` → `PLATFORM_DEFAULT_RATIO[platform]` (`9:16` for TikTok/Instagram Reels/YouTube Shorts; `16:9` for YouTube/LinkedIn/Generic) → falls back to `spec.default_aspect_ratio` with a warning if unsupported.
  * **Resolution**: `request.resolution` (lowercased) or `spec.default_resolution` → falls back with a warning if unsupported (e.g., `4k` on `seedance-2.5` falls back to `720p`).
  * **Duration**: `request.duration_seconds or brief.suggested_duration_seconds or settings.default_duration_seconds`, clamped to `[spec.min_duration, settings.max_duration_seconds]` with a warning if adjusted.
  * **Audio**: `request.generate_audio and spec.supports_audio`.

#### Stage 2: `plan` ([src/director/engine/stages/plan.py](src/director/engine/stages/plan.py))
* **Shot bounds**: Computes `min_shots = max(1, ceil(total / spec.max_duration))` and `max_shots = max(min_shots, min(settings.max_shots, total // spec.min_duration))`.
* **LLM call**: Renders `plan.system.md` + `plan.user.md` (`temperature=0.8`, `max_tokens=6000`) and validates output into `TreatmentDraft` (`logline`, `StyleBible`, `CharacterSpec[]`, `SceneDraft[]` → `ShotDraft[]`).
* **Deterministic post-checks** (`check` hook inside `generate_structured`):
  * `fit_durations` ([src/director/engine/durations.py](src/director/engine/durations.py)) clamps each shot to `[spec.min_duration, spec.max_duration]` and adjusts durations by ±1s (longest shots first) so the sum equals `total_duration` exactly. Impossible shot counts raise `ValueError` with exact bounds hints, triggering an LLM repair retry.
  * Verifies all `shot.asset_ids` exist in `request.assets`; unknown IDs raise `ValueError` and trigger an LLM repair retry.
* **Normalization**: `_to_treatment()` converts `TreatmentDraft` into `Treatment` with 1-based `scene_index` and sequential `shot.index`.

#### Stage 3: `bind_assets` ([src/director/engine/stages/bind_assets.py](src/director/engine/stages/bind_assets.py))
* Pure deterministic rules (no LLM):
  * Any image asset with `role == first_frame` binds as `AssetUsage.FIRST_FRAME` on **shot 1**.
  * Any image asset with `role == last_frame` binds as `AssetUsage.LAST_FRAME` on the **final shot**.
  * Other image assets listed in `shot.asset_ids` (deduplicated in order) bind as `AssetUsage.REFERENCE`.
  * Non-image assets (`video`, `audio`) emit a warning (`"only images are used for now"`).
  * Unused `product`, `logo`, or `character` image assets append a warning to `ctx.warnings`.

#### Stage 4: `compile` ([src/director/engine/stages/compile.py](src/director/engine/stages/compile.py))
* Looks up the registered compiler (`SeedanceCompiler`) for `ctx.spec` and compiles each `Shot` into a `CompiledPrompt`:
  1. **Mode selection** (`BaseVideoCompiler.select_mode`):
     * If frame bindings and reference bindings coexist and `spec.allows_frames_with_references` is `False`, frames win and references drop to text descriptions with a warning.
     * A `last_frame` without a `first_frame` is ignored with a warning.
     * Priority: `first_last_frame` → `image_to_video` → `reference_to_video` (capped at `spec.max_reference_images`) → `text_to_video`.
  2. **Duration clamping** (`_clamp_duration`): Ensures each shot stays within `[spec.min_duration, spec.max_duration]`.
  3. **Prompt assembly & token resolution** (`render_prompt` + `_fit_length`): Substitutes `[[asset:ID]]` tokens and constructs the model-ready prompt string within `spec.max_prompt_chars`.
  4. **Payload wrapping** (`build_payload`): Produces `{endpoint, gateway_payload}` matching the Articog Gateway contract.

4. **Persistence**: `PlanService` saves a deep copy of `PromptPlan` under `(tenant_id, plan.id)` and returns `201 Created`.

---

### 2. Re-Targeting Without LLM Calls (`POST /v1/plans/{plan_id}/recompile`)

`PromptEngine.recompile(plan, target_model)` loads the existing tenant-scoped `PromptPlan`, re-runs `resolve_params()` for the new model's `ModelSpec`, deep-copies the saved `Treatment`, and runs **only `CompileStage`** (`_compile_only`). It saves and returns a new child `PromptPlan` with `meta.recompiled_from = source.id`—instant, deterministic, and zero LLM cost.

---

## Prompt Templates & Prompt Building

Prompt generation operates in two distinct stages: **LLM input templates** (to plan) and **deterministic compiler assembly** (to target a video model).

### 1. Versioned LLM Input Templates (`src/director/prompts/`)

[PromptTemplates](src/director/prompts/templates.py) loads Markdown files from `src/director/prompts/templates/<DIRECTOR_PROMPT_VERSION>/` using Jinja2 with `StrictUndefined` (missing template variables fail immediately). The active `prompt_version` is recorded on every `PromptPlan.meta`.

| Template | Stage | Purpose & Key Instructions | Injected Variables |
|---|---|---|---|
| [understand.system.md](src/director/prompts/templates/v1/understand.system.md) | `understand` | Acts as creative strategist; stays faithful to idea; records defaults in `assumptions`; flags AI-video hazards (on-screen text, unprovided logos, distorted hands) in `must_avoid`; outputs English. | — |
| [understand.user.md](src/director/prompts/templates/v1/understand.user.md) | `understand` | Supplies the user's idea, platform, target model, hints, and supplied assets list (`id \| kind \| role \| label \| description`). | `idea`, `platform`, `model_name`, `duration_hint`, `style_hint`, `language`, `assets` |
| [plan.system.md](src/director/prompts/templates/v1/plan.system.md) | `plan` | Acts as director/cinematographer; enforces 1 clear action & ≤1 camera move per shot, self-contained shot descriptions, recurring `characters`, hook-to-payoff arc, `[[asset:ID]]` tokens, `asset_ids` list, and ~2.5 words/sec voiceover pacing. | — |
| [plan.user.md](src/director/prompts/templates/v1/plan.user.md) | `plan` | Supplies serialized `Brief` plus exact production constraints and available assets. | `brief_json`, `total_duration`, `min_shot`, `max_shot`, `min_shots`, `max_shots`, `aspect_ratio`, `platform`, `generate_audio`, `language`, `style_hint`, `assets` |

### 2. Deterministic Video Prompt Assembly ([src/director/models/compilers/base.py](src/director/models/compilers/base.py))

During `compile`, `BaseVideoCompiler.render_prompt()` converts each model-agnostic `Shot` into a self-contained prompt string (no LLM involved):

1. **Tag mapping**: In `reference_to_video` mode, used reference bindings are mapped 1-based (`@Image1`, `@Image2`, ...).
2. **Token substitution**: Every `[[asset:ID]]` token in `shot.description` is replaced with `@ImageN` (when used as a reference image) or `asset.label` / `asset.role` (when running in text/frame modes or dropped).
3. **Section assembly** (joined in order):
   1. `style.visual_style`
   2. `SeedanceCompiler.mode_notes(...)`:
      * `first_last_frame`: *"The video starts exactly on the first frame image and ends on the last frame image."*
      * `image_to_video`: *"The video starts exactly on the provided first frame image and animates from it."*
      * `reference_to_video`: *"References: @Image1 is `<label|role>`; ..."*
   3. Resolved `shot.description`
   4. Matching `CharacterSpec` descriptions (matched by bound `asset_id` or character `name` in `shot.description`), annotated with `(@ImageN)` when tagged
   5. `Camera: <shot.camera>.`
   6. `Lighting: <shot.lighting or style.lighting>.` *(if set)*
   7. `Color palette: <colors>.` *(if non-empty)*
   8. `Audio: <shot.audio>.` and `Voiceover: "<shot.voiceover>"` *(only if `generate_audio and spec.supports_audio`)*
   9. `Visual notes: <label|role>: <description>.` *(for any dropped asset that had a description)*
   10. `style_notes(ctx)` hook
4. **Length cap (`_fit_length`)**: If longer than `spec.max_prompt_chars` (`2000`), truncates cleanly at the last `". "` boundary under the limit and records a warning.

---

## LLM Providers & Structured-Output Repair Loop

### Validation & Repair Loop ([src/director/llm/base.py](src/director/llm/base.py))

Every LLM call goes through `generate_structured(client, request, max_attempts, post)`:
1. Calls `client.complete_json(request)` to obtain a raw `dict`.
2. Validates against `request.schema` (`Brief` or `TreatmentDraft`) via Pydantic.
3. Runs optional `post(obj)` domain validation (`fit_durations` and asset-ID verification in `PlanStage`).
4. If either step raises `ValueError` (including Pydantic `ValidationError`), appends the error message to `request.user` (`"Your previous answer was rejected: ... Return the complete corrected JSON object."`) and retries up to `DIRECTOR_LLM_MAX_ATTEMPTS` (default `3`).
5. Exhausting attempts raises `LLMOutputInvalid` (`502`).

### Provider Implementations ([src/director/llm/factory.py](src/director/llm/factory.py))

| `DIRECTOR_LLM_PROVIDER` | Implementation | How Structured JSON Is Obtained | Key Env Vars |
|---|---|---|---|
| `fake` *(default)* | [FakeLLMClient](src/director/llm/fake.py) | Deterministic offline generator from `request.context` (zero network/keys). | — |
| `anthropic` | [AnthropicClient](src/director/llm/anthropic_client.py) | Forced tool call (`submit_result`) with `schema.model_json_schema()`. | `ANTHROPIC_API_KEY` (or `DIRECTOR_ANTHROPIC_API_KEY`) |
| `openai` | [OpenAIClient](src/director/llm/openai_client.py) | Chat Completions with `DIRECTOR_LLM_RESPONSE_FORMAT` (`json_schema` default, `json_object`, or `text` + code-fence stripping). Supports custom `DIRECTOR_LLM_BASE_URL` / `OPENAI_BASE_URL`. | `OPENAI_API_KEY` (or `DIRECTOR_OPENAI_API_KEY`) |
| `openrouter` | [OpenAIClient](src/director/llm/openai_client.py) | Same as `openai`, defaulting `base_url` to `https://openrouter.ai/api/v1`. Accepts either `OPENROUTER_API_KEY` or `OPENAI_API_KEY`. | `OPENROUTER_API_KEY` or `OPENAI_API_KEY` |

`OpenAIClient` also supports `DIRECTOR_LLM_REASONING=false` (sets `extra_body={"reasoning": {"enabled": False}}`) to prevent reasoning-enabled models (such as `nvidia/nemotron-3.5-super-vl:free` on OpenRouter) from exhausting `max_tokens` before emitting JSON, and explicitly detects `refusal` and `finish_reason == "length"` truncation.

---

## Supported Video Models & Gateway Payloads

Registered in [src/director/models/registry.py](src/director/models/registry.py) and compiled by [SeedanceCompiler](src/director/models/compilers/seedance.py):

| Model ID | Provider Model | Shot Duration | Aspect Ratios | Resolutions | Max Ref Images | Modes → Gateway Endpoint |
|---|---|---|---|---|---|---|
| `seedance-2.5` | `dreamina-seedance-2-5-260628` | `4–15s` | `16:9`, `9:16`, `1:1`, `4:3`, `3:4`, `21:9` | `480p`, `720p` *(default)*, `1080p` | `0` | `text_to_video` → `seedance-2.5-text-to-video`<br>`image_to_video` → `seedance-2.5-image-to-video` |
| `seedance-2.0` | `dreamina-seedance-2-0-260128` | `4–15s` | `16:9`, `9:16`, `1:1`, `4:3`, `3:4`, `21:9` | `480p`, `720p` *(default)*, `1080p`, `4k` | `9` | `text_to_video` → `seedance-v2.0-t2v`<br>`first_last_frame` → `seedance-2-first-last-frame`<br>`reference_to_video` → `seedance-2-omni-reference` |

Both specs currently set `supports_audio=True`, `allows_frames_with_references=False`, and `max_prompt_chars=2000`.

### Compiled `gateway_payload` Shape

Every compiled shot contains:
```json
{
  "prompt": "...",
  "aspect_ratio": "9:16",
  "duration": 5,
  "resolution": "720p",
  "generate_audio": true
}
```
Mode-specific fields added by `SeedanceCompiler.build_payload()`:
* `image_to_video`: `"image_url": "<first_frame_url>"`
* `first_last_frame`: `"image_url": "<first_frame_url>"`, `"images_list": ["<last_frame_url>"]`
* `reference_to_video`: `"images_list": ["<ref_1_url>", "..."]`

---

## API Reference, Auth & Error Envelope

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/v1/plans` | Required | Idea (+ assets) → `PromptPlan` (`201`) |
| `GET` | `/v1/plans/{id}` | Required | Fetch a plan scoped to caller's `tenant_id` (`200` / `404`) |
| `POST` | `/v1/plans/{id}/recompile` | Required | Recompile existing treatment for another `target_model`, no LLM call (`201`) |
| `GET` | `/v1/models` | Required | List registered `ModelSpec` capabilities (`200`) |
| `GET` | `/healthz` | None | Liveness probe (`{"status": "ok"}`) |
| `GET` | `/readyz` | None | Readiness probe (`{"status": "ready"}`) |

* **Authentication**: Pass `X-API-Key: <key>` matching `DIRECTOR_API_KEYS=tenant:key,...`. Every saved plan is isolated per `tenant_id` (cross-tenant reads return `404`). In `local` or `test`, empty `DIRECTOR_API_KEYS` defaults to `tenant_id="local"`.
* **Docs**: Swagger UI (`/docs`) and `/openapi.json` are enabled in non-production environments and disabled when `DIRECTOR_ENV=production`.
* **Error Envelope** ([src/director/api/errors.py](src/director/api/errors.py)): All errors return:
  ```json
  {
    "error": {
      "code": "unsupported_model",
      "message": "Unknown model 'nope'.",
      "details": {"available": ["seedance-2.0", "seedance-2.5"]},
      "request_id": "..."
    }
  }
  ```
  `DomainError` codes: `unauthorized` (`401`), `not_found` (`404`), `unsupported_model` (`400`), `plan_invalid` (`422`), `validation_error` (`422`), `stage_failed` (`500`), `llm_error` (`502`), `llm_output_invalid` (`502`), `gateway_error` (`502`), `internal_error` (`500`).

---

## Configuration (`DIRECTOR_*` Environment Variables)

Configured in [src/director/core/config.py](src/director/core/config.py) (reads `.env` automatically; see [.env.example](.env.example)):

| Variable | Default | Notes |
|---|---|---|
| `DIRECTOR_ENV` | `local` | `local \| test \| staging \| production`. Staging/prod reject `fake` LLM and require non-empty `DIRECTOR_API_KEYS`. |
| `DIRECTOR_LOG_LEVEL` | `INFO` | Root log level. |
| `DIRECTOR_LOG_JSON` | `true` | Emit structured JSON logs with `request_id`. |
| `DIRECTOR_CORS_ORIGINS` | `""` | Comma-separated allowed origins (`GET`, `POST`). |
| `DIRECTOR_API_KEYS` | `""` | Comma-separated `tenant:key` pairs. |
| `DIRECTOR_LLM_PROVIDER` | `fake` | `fake \| anthropic \| openai \| openrouter`. |
| `DIRECTOR_LLM_MODEL` | `claude-sonnet-5-5` | Model ID sent to the configured provider. |
| `DIRECTOR_LLM_BASE_URL` | `None` | Optional custom OpenAI-compatible base URL (alias: `OPENAI_BASE_URL`). |
| `DIRECTOR_LLM_RESPONSE_FORMAT` | `json_schema` | `json_schema \| json_object \| text` for `OpenAIClient`. |
| `DIRECTOR_LLM_REASONING` | `None` | Set `false` to disable reasoning tokens on OpenRouter reasoning models. |
| `DIRECTOR_LLM_TIMEOUT_S` | `90.0` | SDK request timeout in seconds. |
| `DIRECTOR_LLM_MAX_RETRIES` | `2` | Provider SDK transport retries. |
| `DIRECTOR_LLM_MAX_ATTEMPTS` | `3` | Schema/domain repair loop attempts in `generate_structured`. |
| `ANTHROPIC_API_KEY` | `None` | Also accepts `DIRECTOR_ANTHROPIC_API_KEY`. |
| `OPENAI_API_KEY` | `None` | Also accepts `DIRECTOR_OPENAI_API_KEY`. |
| `OPENROUTER_API_KEY` | `None` | Also accepts `DIRECTOR_OPENROUTER_API_KEY` (falls back to `OPENAI_API_KEY`). |
| `DIRECTOR_PROMPT_VERSION` | `v1` | Folder under `src/director/prompts/templates/`. |
| `DIRECTOR_DEFAULT_DURATION_SECONDS` | `15` | Default runtime when neither request nor brief specifies one. |
| `DIRECTOR_MAX_DURATION_SECONDS` | `120` | Hard upper runtime cap. |
| `DIRECTOR_MAX_SHOTS` | `12` | Upper bound on planned shots per video. |
| `DIRECTOR_STORAGE_BACKEND` | `memory` | Currently `memory` (`InMemoryPlanRepository`). |
| `DIRECTOR_GATEWAY_BASE_URL` | `None` | Reserved for Phase B gateway dispatch. |
| `DIRECTOR_GATEWAY_API_KEY` | `None` | Reserved for Phase B gateway dispatch. |

---

## Quick Start & Verification

### Linux / macOS
```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"            # add ,anthropic,openai for real LLMs
cp .env.example .env               # defaults to offline FakeLLMClient
make test
make run                           # http://localhost:8000/docs
```

### Windows PowerShell (or `uv`)
```powershell
python -m venv .venv               # or: uv venv venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev,openai]"     # or: uv pip install -e ".[dev,openai]"
Copy-Item .env.example .env
pytest -q
ruff check src tests
uvicorn director.main:app --reload --port 8000
```

### Example Request (`POST /v1/plans`)
```bash
curl -s localhost:8000/v1/plans -H 'Content-Type: application/json' -d '{
  "idea": "A 20 second summer ad for our cold brew can",
  "platform": "tiktok",
  "duration_seconds": 20,
  "assets": [{"id":"can1","url":"https://files.articog.in/can.png","role":"product",
              "label":"our cold brew can","description":"matte teal aluminium can"}]
}' | python -m json.tool
```

### Testing with OpenRouter (e.g. `nvidia/nemotron-3.5-super-vl:free`)
In `.env`:
```dotenv
DIRECTOR_ENV=local
DIRECTOR_LLM_PROVIDER=openrouter
DIRECTOR_LLM_MODEL=nvidia/nemotron-3.5-super-vl:free
DIRECTOR_LLM_TIMEOUT_S=120
OPENROUTER_API_KEY=sk-or-v1-...
# DIRECTOR_LLM_REASONING=false
```

### Docker
```bash
docker compose up --build          # API on :8000 (add --profile infra for Postgres 16 + Redis 7)
```

---

## Project Layout & Extensibility

```text
src/director/
  api/            HTTP routes, X-API-Key auth, error envelope, request context middleware
  services/       PlanService application layer
  engine/         Pipeline, PipelineContext, stages (understand, plan, bind_assets, compile), params, durations
  models/         ModelSpec capabilities, ModelRegistry, BaseVideoCompiler, SeedanceCompiler
  llm/            LLMClient protocol, generate_structured repair loop, fake/anthropic/openai clients, factory
  prompts/        Jinja2 PromptTemplates loader + versioned templates (templates/v1/*.md)
  domain/         Pydantic schemas & enums (requests, *Draft LLM contracts, stored PromptPlan)
  repositories/   PlanRepository protocol + InMemoryPlanRepository
  integrations/   GatewayClient protocol + HttpGatewayClient
  core/           Settings (DIRECTOR_*), JSON logging, DomainError hierarchy
  container.py    Composition root
tests/
  conftest.py, test_api.py, test_compilers.py, test_durations.py,
  test_gateway_client.py, test_llm_factory.py, test_pipeline.py, test_structured.py
```

* **Add a video model**: Add a `ModelSpec` and (if prompt/payload format differs) a `BaseVideoCompiler` subclass in `src/director/models/`, and register both in [src/director/models/registry.py](src/director/models/registry.py). No engine change.
* **Add an LLM provider**: Implement `LLMClient.complete_json` in `src/director/llm/` and wire it in [src/director/llm/factory.py](src/director/llm/factory.py).
* **Add a pipeline stage** (e.g., keyframes, safety review, critic): Implement the `Stage` protocol and insert it into `PromptEngine._full` in [src/director/engine/engine.py](src/director/engine/engine.py).
* **Iterate on prompts**: Copy `src/director/prompts/templates/v1` to `v2`, edit templates, and set `DIRECTOR_PROMPT_VERSION=v2`.

---

## Pre-Launch Checklist & Roadmap

### Verify Before Launch
* Confirm Seedance duration bounds (`4–15s`), reference-image limit (`9`), and max prompt length (`2000`) in [src/director/models/registry.py](src/director/models/registry.py) against BytePlus ModelArk docs.
* Confirm gateway payload field names (`image_url`, `images_list`, endpoint slugs) in [src/director/models/compilers/seedance.py](src/director/models/compilers/seedance.py) match the Articog Gateway contract.
* Gateway browser auth uses Supabase cookies; service-to-service dispatch requires a server-token path on the gateway ([src/director/integrations/gateway.py](src/director/integrations/gateway.py)).

### Roadmap (from [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md))
* **Phase A (current)**: Prompt engine, model registry, compilers, FastAPI API, offline tests.
* **Phase B**: Postgres + Alembic repositories (`projects`, `shots`, `jobs`), gateway dispatch with service auth.
* **Phase C**: Durable workflows (Temporal / Inngest / ARQ + Redis) for async shot execution, polling, retries, and resume.
* **Phase D**: Keyframe generation stage (Nano Banana / GPT Image), per-shot regeneration, ffmpeg stitching, music/VO mixing.
* **Phase E**: Redis rate limiting, credit pre-checks, OpenTelemetry + Sentry, prompt evals, and critic stage.
