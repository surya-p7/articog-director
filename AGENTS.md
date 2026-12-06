# Guidance for AI coding agents / contributors

Project: Articog Director - FastAPI prompt engine. Read `README.md` and `docs/ARCHITECTURE.md` first.

## Rules
- Dependencies point inward: `api -> services -> engine -> (models, llm, domain)`. `domain` imports nothing from other layers.
- Routes contain no business logic; they call `container.plans` (PlanService).
- Concrete implementations are chosen only in `container.py` / `llm/factory.py` / `models/registry.py`.
- Never trust LLM output: validate into a pydantic *Draft model; enforce numbers (durations, counts) in code, not in prompts.
- Model-specific knowledge lives in `ModelSpec` + a compiler. Never branch on model ids inside the engine.
- All errors raised to clients are `DomainError` subclasses (`core/errors.py`); never leak provider errors or stack traces.
- Every new behaviour needs a test. Tests must run offline (use `FakeLLMClient`).
- Commands: `make test`, `make lint`, `make run`.
- Never commit secrets. Config only through `DIRECTOR_*` env vars (`core/config.py`).
