# Articog Director — Complete Technical Architecture, Flow Diagrams & Tech Stack

This document describes the complete internal architecture, end-to-end execution flows, decision logic, and technology stack of **Articog Director** (`Phase A`: Prompt Engine & API service).

---

## 1. System Context & Platform Position

Articog Director sits between the user-facing **Articog Studio** frontend and the **Articog Gateway** media execution service. While the gateway executes *one generation job on one model*, Director owns creative interpretation, constraint resolution, multi-shot planning, asset binding, and model-specific prompt compilation.

```mermaid
flowchart LR
    Browser["Browser / Client"] -->|"HTTPS"| Studio["Articog Studio (Next.js, Vercel)"]
    Studio -->|"POST /v1/plans + X-API-Key"| Director["Articog Director (FastAPI, This Repo)"]
    Director -->|"Structured JSON Calls"| LLM["LLM Providers (Anthropic / OpenAI / OpenRouter / Fake)"]
    Director -->|"PromptPlan (Compiled Shots)"| Studio
    Studio -->|"Dispatch Shot Jobs"| Gateway["Articog Gateway (Credits, Storage, Model Providers)"]
    Director -.->|"Phase B: Service Dispatch via HttpGatewayClient"| Gateway
    Gateway -->|"Video Generation"| VideoModels["Seedance 2.0 / 2.5 (BytePlus ModelArk)"]
    Director -.->|"Phase B+: Future Persistence & Queues"| Infra["Postgres 16 + Redis 7"]
```

*(Note: Articog Studio and Articog Gateway are external services in separate repositories. In Phase A, `HttpGatewayClient` is implemented in `src/director/integrations/gateway.py` and unit-tested offline, but job dispatch is not yet wired into `PlanService`.)*

---

## 2. Layered Software Architecture & Dependency Rules

The codebase enforces strict **inward-pointing dependencies**:

`api -> services -> engine -> (models, llm, domain)`

* `domain` has **zero** imports from any other internal package.
* `api` routes contain **no** business logic; they authenticate the caller and delegate to `PlanService` or `ModelRegistry`.
* `container.py` is the **composition root**—the only place concrete implementations are selected and wired together (aside from `llm/factory.py` and `models/registry.py`).

```mermaid
flowchart TD
    Main["main.py / app.py (FastAPI + Middleware)"] --> Container["container.py (Composition Root)"]
    Main --> Routes["api/routes/* (plans, models, health)"]
    Routes --> Deps["api/deps.py (X-API-Key Auth -> Principal)"]
    Routes --> Service["services/plans.py (PlanService)"]
    Main --> ApiErrors["api/errors.py (Error Envelope Handlers)"]

    Container --> Service
    Container --> Engine["engine/engine.py (PromptEngine)"]
    Container --> Repo["repositories/memory.py (InMemoryPlanRepository)"]
    Container --> Registry["models/registry.py (ModelRegistry)"]
    Container --> LLMFactory["llm/factory.py (build_llm)"]
    Container --> Templates["prompts/templates.py (PromptTemplates)"]

    Service --> Engine
    Service --> RepoRepo["repositories/base.py (PlanRepository Protocol)"]

    Engine --> Pipeline["engine/pipeline.py (Pipeline & Stage Runner)"]
    Pipeline --> Stages["engine/stages/* (understand, plan, bind_assets, compile)"]
    Stages --> Params["engine/params.py & durations.py"]
    Stages --> LLMBase["llm/base.py (generate_structured Repair Loop)"]
    Stages --> Templates
    Stages --> Compilers["models/compilers/* (BaseVideoCompiler, SeedanceCompiler)"]

    LLMFactory --> LLMClients["llm/* (Fake, Anthropic, OpenAI/OpenRouter)"]
    Registry --> ModelSpec["models/spec.py (ModelSpec)"]
    Compilers --> ModelSpec

    Stages --> Domain["domain/* (enums.py, models.py)"]
    Service --> Domain
    Compilers --> Domain
    RepoRepo --> Domain
    Core["core/* (config.py, errors.py, logging.py)"] --> Domain
```

### Module Responsibilities

| Layer | Directory / File | Responsibility |
|---|---|---|
| **Entrypoint & App** | `src/director/main.py`, `app.py` | Creates ASGI app, registers lifespan cleanup (`container.aclose()`), CORS, `RequestContextMiddleware`, exception handlers, and routers (`/v1`, `/healthz`). |
| **Composition Root** | `src/director/container.py` | Instantiates `Settings`, `LLMClient`, `ModelRegistry`, `PromptTemplates`, `PromptEngine`, `InMemoryPlanRepository`, and `PlanService`. |
| **API Layer** | `src/director/api/` | HTTP routes (`plans.py`, `models.py`, `health.py`), constant-time `X-API-Key` tenant resolution (`deps.py`), request ID logging (`middleware.py`), JSON error envelope (`errors.py`). |
| **Service Layer** | `src/director/services/plans.py` | Orchestrates `PromptEngine` execution and tenant-scoped persistence (`create`, `get`, `recompile`). |
| **Engine Layer** | `src/director/engine/` | `Pipeline` execution loop, `PipelineContext`, 4 pipeline stages, deterministic parameter resolution (`params.py`), and duration fitting (`durations.py`). |
| **Models & Compilers** | `src/director/models/` | Frozen `ModelSpec` capability contracts, `ModelRegistry`, abstract `BaseVideoCompiler`, and `SeedanceCompiler`. |
| **LLM Abstraction** | `src/director/llm/` | `LLMClient` protocol, `generate_structured()` retry/repair loop, `FakeLLMClient`, `AnthropicClient`, `OpenAIClient` (OpenAI + OpenRouter + custom `base_url`). |
| **Prompt Templates** | `src/director/prompts/` | Jinja2 loader (`StrictUndefined`) reading versioned Markdown templates under `templates/v1/`. |
| **Domain** | `src/director/domain/` | Enums (`AspectRatio`, `Platform`, `AssetKind`, `AssetRole`, `AssetUsage`, `GenerationMode`) and Pydantic models (`IdeaRequest`, `Brief`, `*Draft`, `PromptPlan`). |
| **Repositories** | `src/director/repositories/` | `PlanRepository` protocol and `InMemoryPlanRepository` keyed by `(tenant_id, plan_id)`. |
| **Integrations** | `src/director/integrations/gateway.py` | `GatewayClient` protocol and `HttpGatewayClient` (`httpx.AsyncClient`) for Phase B gateway job submission & polling. |
| **Core** | `src/director/core/` | `Settings` (`DIRECTOR_*` env vars + production guards), `DomainError` hierarchy, JSON/plain logging with `ContextVar` request ID. |

---

## 3. End-to-End Request & Pipeline Workflows

### 3.1 Full Plan Generation (`POST /v1/plans`)

```mermaid
sequenceDiagram
    autonumber
    actor Client
    participant MW as RequestContextMiddleware
    participant Auth as get_principal (deps.py)
    participant Route as POST /v1/plans
    participant Svc as PlanService
    participant Eng as PromptEngine
    participant LLM as LLMClient
    participant Comp as SeedanceCompiler
    participant Repo as PlanRepository

    Client->>MW: POST /v1/plans (IdeaRequest JSON + X-API-Key)
    MW->>MW: Set request_id_var (X-Request-ID or UUID4)
    MW->>Auth: Validate X-API-Key via secrets.compare_digest
    Auth-->>Route: Principal(tenant_id)
    Route->>Route: Pydantic StrictBase validates IdeaRequest
    Route->>Svc: create(tenant_id, request)
    Svc->>Eng: create_plan(request)
    Eng->>Eng: registry.get(target_model) -> ModelSpec

    Note over Eng,LLM: Stage 1: understand
    Eng->>LLM: generate_structured(understand.md -> Brief)
    LLM-->>Eng: Validated Brief
    Eng->>Eng: resolve_params() -> aspect_ratio, resolution, duration, audio

    Note over Eng,LLM: Stage 2: plan (with post=check repair loop)
    Eng->>LLM: generate_structured(plan.md -> TreatmentDraft)
    LLM-->>Eng: TreatmentDraft
    Eng->>Eng: fit_durations() + check asset_ids -> Treatment

    Note over Eng: Stage 3: bind_assets (deterministic rules)
    Eng->>Eng: Pin FIRST_FRAME (shot 1), LAST_FRAME (final shot), REFERENCEs

    Note over Eng,Comp: Stage 4: compile (deterministic per-shot compilation)
    loop For each Shot in Treatment
        Eng->>Comp: compile_shot(shot, CompileContext)
        Comp-->>Eng: CompiledPrompt (endpoint, prompt, gateway_payload)
    end

    Eng-->>Svc: PromptPlan
    Svc->>Repo: save(tenant_id, plan)
    Svc-->>Route: PromptPlan
    Route-->>MW: HTTP 201 JSON
    MW-->>Client: HTTP 201 + X-Request-ID + structured access log
```

### 3.2 Zero-LLM Model Recompilation (`POST /v1/plans/{plan_id}/recompile`)

When switching a previously generated storyboard to another video model (for example, `seedance-2.5` to `seedance-2.0`), Articog Director skips the LLM completely and only re-runs parameter resolution and `CompileStage`:

```mermaid
sequenceDiagram
    autonumber
    actor Client
    participant Svc as PlanService
    participant Repo as PlanRepository
    participant Eng as PromptEngine
    participant Reg as ModelRegistry
    participant Comp as BaseVideoCompiler

    Client->>Svc: POST /v1/plans/{id}/recompile (target_model)
    Svc->>Repo: get(tenant_id, plan_id)
    Repo-->>Svc: source PromptPlan (or 404 NotFound)
    Svc->>Eng: recompile(source, target_model)
    Eng->>Reg: get(target_model) -> new ModelSpec
    Eng->>Eng: resolve_params(new spec, source.params.duration_seconds)
    Eng->>Eng: Deep-copy source.treatment
    Eng->>Comp: Run _compile_only Pipeline (CompileStage only)
    Comp-->>Eng: New CompiledPrompt list
    Eng-->>Svc: Child PromptPlan (meta.recompiled_from = source.id)
    Svc->>Repo: save(tenant_id, new_plan)
    Svc-->>Client: HTTP 201 New PromptPlan (0 LLM calls)
```

---

## 4. Internal Engine Decision Flows

### 4.1 LLM Structured Output & Bounded Repair Loop (`generate_structured`)

LLM responses are treated as untrusted input. Every LLM stage goes through `generate_structured()` in `src/director/llm/base.py`:

```mermaid
flowchart TD
    Start["Build LLMRequest (system, user, schema, context)"] --> Call["attempt = 1 .. DIRECTOR_LLM_MAX_ATTEMPTS (default 3)"]
    Call --> Complete["await client.complete_json(current_request)"]
    Complete -->|"Provider SDK / Network Error"| Err502["Raise LLMError (HTTP 502)"]
    Complete -->|"Raw dict"| Validate["schema.model_validate(raw)"]
    Validate -->|"ValidationError"| RecordErr["Summarize error text"]
    Validate -->|"Valid Pydantic model"| HasPost{"post check provided?"}
    HasPost -->|"No (Stage 1: Brief)"| Success["Return validated model"]
    HasPost -->|"Yes (Stage 2: check)"| RunPost["fit_durations() + check unknown asset_ids"]
    RunPost -->|"ValueError"| RecordErr
    RunPost -->|"OK"| Success
    RecordErr --> RetryCheck{"attempt < max_attempts?"}
    RetryCheck -->|"Yes"| Append["Append rejection reason to user prompt"] --> Call
    RetryCheck -->|"No"| Fail["Raise LLMOutputInvalid (HTTP 502)"]
```

### 4.2 Deterministic Duration Fitting (`fit_durations`)

In `PlanStage`, `fit_durations(durations, total, lo, hi)` ensures shot durations sum **exactly** to `total_duration` with every shot bounded by `[spec.min_duration, spec.max_duration]`:
1. Rejects impossible shot counts immediately (`n * lo > total` or `n * hi < total`), returning an explicit shot-count hint to the LLM repair loop.
2. Clamps each shot to `[lo, hi]`.
3. Nudges durations by `+1` or `-1` second per iteration (longest shots first) until `sum(result) == total`.

### 4.3 Asset Binding & Compiler Mode Selection

`BindAssetsStage` attaches `AssetBinding` entries to shots (`FIRST_FRAME` on shot 1, `LAST_FRAME` on final shot, `REFERENCE` for `shot.asset_ids` images). Then `BaseVideoCompiler.select_mode()` resolves model capability limits:

```mermaid
flowchart TD
    Bindings["Shot Bindings (first, last, refs)"] --> Conflict{"(first or last) AND refs AND NOT spec.allows_frames_with_references?"}
    Conflict -->|"Yes (Seedance)"| DropRefs["Drop refs to text notes + add warning"] --> LoneLast
    Conflict -->|"No"| LoneLast{"last present without first?"}
    LoneLast -->|"Yes"| DropLast["Ignore last frame + add warning"] --> CheckBoth
    LoneLast -->|"No"| CheckBoth{"first AND last AND FIRST_LAST_FRAME in endpoints?"}

    CheckBoth -->|"Yes"| ModeFL["Mode: first_last_frame (image_url + images_list)"]
    CheckBoth -->|"No"| CheckFirst{"first AND IMAGE_TO_VIDEO in endpoints?"}
    CheckFirst -->|"Yes"| ModeI2V["Mode: image_to_video (image_url; warn if last dropped)"]
    CheckFirst -->|"No"| CheckRefs{"refs AND REFERENCE_TO_VIDEO in endpoints AND max_reference_images > 0?"}
    CheckRefs -->|"Yes"| ModeRef["Mode: reference_to_video (slice to max_reference_images -> images_list)"]
    CheckRefs -->|"No"| ModeT2V["Mode: text_to_video (warn if assets dropped)"]

    ModeRef --> Render["render_prompt: map [[asset:ID]] to @Image1..@ImageN"]
    ModeFL --> RenderText["render_prompt: map [[asset:ID]] to asset.label or role"]
    ModeI2V --> RenderText
    ModeT2V --> RenderText
    Render --> Fit["Clamp duration + trim prompt <= max_prompt_chars (2000)"]
    RenderText --> Fit
    Fit --> Payload["SeedanceCompiler.build_payload() -> endpoint + gateway_payload"]
```

---

## 5. Domain Data Model Lifecycle

The domain separates strict external API contracts, lenient LLM output contracts, and immutable stored outputs:

```mermaid
classDiagram
    class IdeaRequest {
        +str idea
        +list~Asset~ assets
        +str target_model
        +Platform platform
        +AspectRatio aspect_ratio
        +int duration_seconds
        +str resolution
        +bool generate_audio
    }
    class Brief {
        +str goal
        +str audience
        +list~str~ tone
        +str key_message
        +str subject
        +str setting
        +list~str~ must_avoid
        +list~str~ assumptions
        +int suggested_duration_seconds
    }
    class TreatmentDraft {
        +str logline
        +StyleBible style
        +list~CharacterSpec~ characters
        +list~SceneDraft~ scenes
    }
    class Treatment {
        +str logline
        +StyleBible style
        +list~CharacterSpec~ characters
        +list~Scene~ scenes
        +all_shots() list~Shot~
    }
    class CompiledPrompt {
        +int shot_index
        +str model_id
        +str mode
        +str endpoint
        +str prompt
        +dict gateway_payload
        +int duration_seconds
        +list~str~ warnings
    }
    class PromptPlan {
        +str id
        +datetime created_at
        +IdeaRequest request
        +ResolvedParams params
        +Brief brief
        +Treatment treatment
        +list~CompiledPrompt~ prompts
        +list~str~ warnings
        +PlanMeta meta
    }

    IdeaRequest --> PromptPlan : "input"
    Brief --> PromptPlan : "stage 1 output"
    TreatmentDraft ..> Treatment : "normalized in stage 2"
    Treatment --> PromptPlan : "stored treatment"
    CompiledPrompt --> PromptPlan : "stage 4 output"
```

---

## 6. Complete Tech Stack & Technologies Used

| Category | Technology / Library | Version / Spec | Where & How It Is Used |
|---|---|---|---|
| **Language** | Python | `>= 3.11` (3.12 in Docker, 3.13 tested locally) | `StrEnum`, `from __future__ import annotations`, `datetime.UTC`, async coroutines, `Protocol` typing. |
| **Web Framework** | FastAPI | `>= 0.115` | REST API routing (`/v1/plans`, `/v1/models`, `/healthz`, `/readyz`), OpenAPI schema generation, dependency injection (`Depends`), `APIKeyHeader` security scheme. |
| **ASGI Server & Middleware** | Uvicorn (`standard`) + Starlette | `>= 0.30` | Async HTTP serving (`uvicorn director.main:app`), `BaseHTTPMiddleware` for request IDs/timing, `CORSMiddleware`. |
| **Data Validation** | Pydantic v2 | `>= 2.7` | Strict API schemas (`extra="forbid"`, regex & length constraints, `@model_validator`), JSON schema generation for LLMs, model serialization. |
| **Configuration** | `pydantic-settings` | `>= 2.3` | `DIRECTOR_*` environment variables, `.env` loading, `AliasChoices` for provider keys/URLs, `SecretStr` masking, fail-closed staging/production validators. |
| **Prompt Templating** | Jinja2 | `>= 3.1` | Loads versioned Markdown templates (`templates/v1/*.md`) with `StrictUndefined` to catch missing template variables immediately. |
| **HTTP Client** | `httpx` | `>= 0.27` | `HttpGatewayClient` async client for Articog Gateway dispatch/polling; `ASGITransport` and `MockTransport` for offline API & gateway tests. |
| **LLM SDK — Anthropic** | `anthropic` *(optional extra)* | `>= 0.40` | `AsyncAnthropic` using forced `tool_choice` (`submit_result`) for reliable structured JSON output. |
| **LLM SDK — OpenAI / OpenRouter** | `openai` *(optional extra)* | `>= 1.50` | `AsyncOpenAI` supporting OpenAI, OpenRouter (`https://openrouter.ai/api/v1`), custom `base_url`, `json_schema`/`json_object`/`text` modes, and `extra_body.reasoning`. |
| **Security & Auth** | Python `secrets` + `SecretStr` | stdlib | Constant-time `secrets.compare_digest` across all configured API keys; `SecretStr` prevents accidental credential serialization. |
| **Observability** | Python `logging` + `contextvars` + `perf_counter` | stdlib | `JsonFormatter` outputs structured JSON logs tagged with `request_id_var` and per-stage `timings_ms`. |
| **Storage (Phase A)** | In-Memory Store | stdlib `dict` | `InMemoryPlanRepository` stores deep-copied `PromptPlan` objects keyed by `(tenant_id, plan.id)` behind the `PlanRepository` protocol. |
| **Packaging & Build** | `hatchling` (`pyproject.toml`) | PEP 517/621 | Builds the `director` wheel from `src/director` and defines optional dependency groups (`dev`, `anthropic`, `openai`). |
| **Containerization** | Docker + Docker Compose | `python:3.12-slim` | Multi-stage non-root (`uid 10001`) Dockerfile with `/healthz` check; Compose defines `api` plus `infra` profile (`postgres:16`, `redis:7`) for Phases B–E. |
| **Testing & Quality** | `pytest`, `pytest-asyncio`, `ruff`, `mypy` (`pydantic.mypy`) | `dev` extra | 40 offline tests (sync + async), strict ruff lint/format rules (`E`, `F`, `I`, `UP`, `B`, `ASYNC`), static type checking, and GitHub Actions CI (`.github/workflows/ci.yml`). |

---

## 7. Security, Error Handling & Fail-Closed Design

* **Fail-closed production config** (`Settings._production_guards` in `src/director/core/config.py`):
  * When `DIRECTOR_ENV` is `staging` or `production`, startup raises `ValueError` if `DIRECTOR_API_KEYS` is empty or `DIRECTOR_LLM_PROVIDER=fake`.
  * Production disables `/docs` and `/openapi.json` in `src/director/app.py`.
* **Tenant isolation**:
  * Every `PlanRepository.save()` and `get()` takes `tenant_id`. Reading another tenant's `plan_id` returns `404 not_found` (preventing ID enumeration).
* **Unified error envelope** (`src/director/api/errors.py`):
  * All `DomainError` subclasses, FastAPI `RequestValidationError`s, and unhandled `Exception`s (including `StageFailed` wrappers from `Pipeline.run()`) serialize as `{"error": {"code", "message", "details", "request_id"}}` so internal stack traces and raw SDK credentials never leak to clients.

---

## 8. Evolution Roadmap (Phase A to Phase E)

| Phase | Architectural Additions |
|---|---|
| **Phase A (Implemented)** | Stateless 4-stage prompt engine, `ModelRegistry`, `SeedanceCompiler`, `OpenAI`/`OpenRouter`/`Anthropic`/`Fake` LLM clients, repair loop, FastAPI API, in-memory tenant store, offline test suite. |
| **Phase B** | Replace `InMemoryPlanRepository` in `container.py` with Postgres + Alembic (`projects`, `shots`, `jobs`), add server-to-server auth for `HttpGatewayClient`, wire `/readyz` to DB checks. |
| **Phase C** | Durable workflow runner (Temporal / Inngest / ARQ + Redis 7) to orchestrate async shot job submission, polling, retries, and resume. |
| **Phase D** | Keyframe continuity `Stage` (Nano Banana / GPT Image), per-shot regeneration, `ffmpeg` stitching worker, music & voiceover mixing. |
| **Phase E** | Redis-backed per-tenant rate limiting, credit pre-checks, OpenTelemetry + Sentry instrumentation, automated prompt evals, and a critic `Stage`. |
