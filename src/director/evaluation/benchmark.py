"""Run prompt benchmarks. Fake mode is the default; video generation is never dispatched."""
from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from typing import Any

from pydantic import Field

from director.core.config import Settings
from director.core.errors import DomainError, PlanInvalid
from director.domain.enums import GenerationMode
from director.domain.models import CompiledPrompt, StrictBase
from director.engine.engine import PromptEngine
from director.engine.params import resolve_params
from director.evaluation.dataset import BenchmarkCase, load_cases
from director.evaluation.metrics import check_plan, summarize
from director.intelligence.context_builder import request_context
from director.llm.base import LLMClient, LLMRequest, ProviderUsage, generate_structured
from director.llm.factory import build_llm
from director.models.registry import ModelRegistry, build_default_registry
from director.prompts.templates import PromptTemplates

ARMS = ("raw", "generic", "v1", "v2")


class GenericPrompt(StrictBase):
    prompt: str = Field(min_length=1, max_length=4000)


class CountingClient:
    def __init__(self, client: LLMClient):
        self.client = client
        self.provider, self.model = client.provider, client.model
        self.calls = 0
        self.requested = 0
        self.usage: list[ProviderUsage] = []

    async def complete_json(self, request: LLMRequest) -> dict[str, Any]:
        self.calls += 1
        self.requested += request.max_tokens
        if self.provider == "fake" and request.stage == "generic":
            return {"prompt": request.context["idea"]}
        def capture(usage: ProviderUsage) -> None:
            self.usage.append(usage)
            if request.usage_callback is not None:
                request.usage_callback(usage)

        return await self.client.complete_json(replace(request, usage_callback=capture))

    async def aclose(self) -> None:
        await self.client.aclose()


def baseline_eligible(case: BenchmarkCase, registry: ModelRegistry) -> bool:
    req = case.request
    spec = registry.get(req.target_model)
    return (
        not req.assets and req.duration_seconds is not None
        and spec.min_duration <= req.duration_seconds <= spec.max_duration
        and GenerationMode.TEXT_TO_VIDEO in spec.endpoints
    )


async def baseline(
    case: BenchmarkCase, arm: str, client: CountingClient, registry: ModelRegistry, settings: Settings
) -> list[CompiledPrompt]:
    req = case.request
    spec = registry.get(req.target_model)
    params = resolve_params(req, spec, suggested_duration=None, default_duration=settings.default_duration_seconds,
                            max_duration=settings.max_duration_seconds, warnings=[])
    text = req.idea
    if arm == "generic":
        result = await generate_structured(
            client,
            LLMRequest(
                stage="generic", system="Improve the user's idea into one clear video generation prompt. "
                "Preserve explicit requirements, use concrete visual direction, and return the schema only.",
                user=json.dumps({"request": request_context(req), "resolved": params.model_dump(mode="json")}),
                schema=GenericPrompt, temperature=0.7, max_tokens=2000, context={"idea": req.idea},
            ),
            max_attempts=1,
        )
        text = result.prompt
    if len(text) > spec.max_prompt_chars or "[[asset:" in text:
        raise PlanInvalid("Baseline prompt is incompatible with the internal model contract.")
    payload = {"prompt": text, "duration": params.duration_seconds, "aspect_ratio": params.aspect_ratio.value,
               "resolution": params.resolution, "generate_audio": params.generate_audio}
    return [CompiledPrompt(shot_index=1, model_id=spec.id, mode=GenerationMode.TEXT_TO_VIDEO.value,
                           endpoint=spec.endpoints[GenerationMode.TEXT_TO_VIDEO], prompt=text,
                           gateway_payload=payload, duration_seconds=params.duration_seconds)]


async def run_case(
    case: BenchmarkCase, arm: str, client: LLMClient, registry: ModelRegistry, settings: Settings,
    *, quality_review: str = "off",
) -> dict[str, Any]:
    row: dict[str, Any] = {"case_id": case.id, "category": case.category, "arm": arm,
                           "target_model": case.request.target_model, "status": "skipped",
                           "expected_v2": case.expected_v2, "expectation_met": None}
    if arm in ("raw", "generic") and not baseline_eligible(case, registry):
        return row | {"skip_reason": "baseline restricted to asset-free single-clip requests"}
    counted = CountingClient(client)
    start = perf_counter()
    try:
        async with asyncio.timeout(settings.plan_timeout_s):
            if arm in ("raw", "generic"):
                prompts = await baseline(case, arm, counted, registry, settings)
                checks = None
                meta = None
            else:
                cfg = settings.model_copy(update={"prompt_version": arm,
                                                   "quality_review": quality_review if arm == "v2" else "off"})
                engine = PromptEngine(llm=counted, templates=PromptTemplates(arm), registry=registry, settings=cfg)
                plan = await engine.create_plan(case.request)
                prompts = plan.prompts
                checks = check_plan(plan, registry.get(case.request.target_model))
                meta = plan.meta.model_dump(mode="json")
            row.update(status="success", checks=checks, meta=meta,
                       prompts=[p.model_dump(mode="json") for p in prompts])
            if arm == "v2" and case.expected_v2 != "observe":
                row["expectation_met"] = case.expected_v2 == "success" and all(checks.values())
    except DomainError as exc:
        row.update(status="rejected" if isinstance(exc, PlanInvalid) else "failed", error_code=exc.code)
        if arm == "v2" and case.expected_v2 != "observe":
            row["expectation_met"] = case.expected_v2 == "rejected" and isinstance(exc, PlanInvalid)
    except TimeoutError:
        row.update(status="failed", error_code="benchmark_timeout")
        if arm == "v2" and case.expected_v2 != "observe":
            row["expectation_met"] = False
    row.update(latency_ms=round((perf_counter() - start) * 1000, 3),
               logical_calls=counted.calls, requested_output_tokens=counted.requested,
               provider_usage={
                   "responses_with_usage": len(counted.usage),
                   "complete": counted.calls > 0 and len(counted.usage) == counted.calls,
                   "input_tokens": sum(u.input_tokens for u in counted.usage) if counted.usage else None,
                   "output_tokens": sum(u.output_tokens for u in counted.usage) if counted.usage else None,
                   "cache_read_input_tokens": sum(u.cache_read_input_tokens for u in counted.usage) if counted.usage else None,
                   "cache_creation_input_tokens": sum(u.cache_creation_input_tokens for u in counted.usage) if counted.usage else None,
               })
    return row


def generation_manifest(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Export only comparable four-arm single-clip jobs with identical execution settings."""
    groups: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row["case_id"], {})[row["arm"]] = row
    result = []
    for case_id, arms in groups.items():
        if any(arm not in arms or arms[arm]["status"] != "success"
               or len(arms[arm]["prompts"]) != 1 for arm in ARMS):
            continue
        jobs = [arms[arm]["prompts"][0] for arm in ARMS]
        signatures = [
            (j["model_id"], j["endpoint"], {k: v for k, v in j["gateway_payload"].items() if k != "prompt"})
            for j in jobs
        ]
        if any(sig != signatures[0] for sig in signatures[1:]) or any(j["mode"] != "text_to_video" for j in jobs):
            continue
        if any(arms[arm].get("checks") and not all(arms[arm]["checks"].values()) for arm in ("v1", "v2")):
            continue
        result.append({"case_id": case_id, "jobs": dict(zip(ARMS, jobs, strict=True))})
    return result


def select_cases(
    cases: list[BenchmarkCase], registry: ModelRegistry, settings: Settings,
    *, case_ids: list[str] | None = None, matched_only: bool = False, limit: int | None = None,
) -> list[BenchmarkCase]:
    if limit is not None and limit < 1:
        raise ValueError("Case limit must be positive")
    if case_ids and limit is not None:
        raise ValueError("Use either explicit case IDs or a limit, not both")
    by_id = {case.id: case for case in cases}
    if case_ids:
        if len(set(case_ids)) != len(case_ids) or not set(case_ids) <= by_id.keys():
            raise ValueError("Case IDs must be unique and present in the dataset")
        cases = [by_id[case_id] for case_id in case_ids]
    if matched_only:
        eligible = [
            case for case in cases
            if case.expected_v2 == "success"
            and baseline_eligible(case, registry)
            and case.request.duration_seconds <= settings.max_duration_seconds
            and len(case.request.idea) <= registry.get(case.request.target_model).max_prompt_chars
            and "[[asset:" not in case.request.idea
        ]
        if case_ids and len(eligible) != len(cases):
            raise ValueError("Explicit cases must all satisfy matched-pilot eligibility")
        cases = eligible
    if limit is not None:
        cases = cases[:limit]
    if not cases:
        raise ValueError("No benchmark cases match the selection")
    return cases


def allowance_bounds(settings: Settings, case_count: int) -> dict[str, int]:
    # One generic call plus two engine arms, each with a shared per-plan budget.
    return {
        "worst_case_logical_calls": case_count * (1 + 2 * settings.plan_max_llm_calls),
        "worst_case_requested_output_tokens": case_count * (2000 + 2 * settings.plan_max_output_tokens),
    }


def live_preflight(args: argparse.Namespace, settings: Settings, case_count: int) -> dict[str, int]:
    if not getattr(args, "case_id", None) and (args.limit is None or args.limit < 1):
        raise ValueError("Live runs require a positive explicit case limit or explicit case IDs")
    bounds = allowance_bounds(settings, case_count)
    calls = bounds["worst_case_logical_calls"]
    output = bounds["worst_case_requested_output_tokens"]
    call_cap = getattr(args, "max_live_calls", None)
    output_cap = getattr(args, "max_live_output_tokens", None)
    if call_cap is None or output_cap is None or calls > call_cap or output > output_cap:
        raise ValueError(
            f"Live run requires explicit caps covering at most {calls} logical calls "
            f"and {output} requested output tokens under current settings."
        )
    return bounds


def prepare(args: argparse.Namespace) -> tuple[list[BenchmarkCase], str, Settings, ModelRegistry]:
    cases, digest = load_cases(args.dataset)
    planning = getattr(args, "preflight_only", False)
    settings = Settings() if args.allow_live_llm or planning else Settings(
        _env_file=None, env="test", llm_provider="fake", asset_inspection=False,
        storage_backend="memory", admission_enabled=False, metrics_enabled=False,
    )
    if settings.asset_inspection:
        raise ValueError("Benchmark requires asset inspection disabled; no trusted image resolver is configured")
    registry = build_default_registry()
    cases = select_cases(
        cases, registry, settings, case_ids=getattr(args, "case_id", None),
        matched_only=getattr(args, "matched_only", False), limit=args.limit,
    )
    # Validate all selected model identifiers before a live call can occur.
    for case in cases:
        registry.get(case.request.target_model)
    return cases, digest, settings, registry


def selection_details(cases: list[BenchmarkCase], args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case_ids": [case.id for case in cases],
        "matched_only": getattr(args, "matched_only", False),
        "categories": {name: sum(case.category == name for case in cases)
                       for name in sorted({case.category for case in cases})},
    }


def preview(args: argparse.Namespace) -> dict[str, Any]:
    """Load settings and dataset only. Never instantiate a provider client."""
    if not getattr(args, "case_id", None) and args.limit is None:
        raise ValueError("Preflight requires a positive explicit case limit or explicit case IDs")
    cases, digest, settings, registry = prepare(args)
    return {
        "mode": "preflight_only", "dataset_sha256": digest, "revision": args.revision,
        "provider": settings.llm_provider, "llm_model": settings.llm_model,
        "quality_review": args.quality_review, "cases": len(cases),
        "selection": selection_details(cases, args),
        "baseline_eligible_cases": sum(baseline_eligible(case, registry) for case in cases),
        "required_caps": allowance_bounds(settings, len(cases)),
        "provider_client_created": False, "video_generation_performed": False,
        "limitations": [
            "Eligibility does not guarantee a matched single-clip output.",
            "Caps count logical calls and requested output allowances, not dollars or input tokens.",
            "Settings, credentials and provider availability are not live-verified.",
        ],
    }


async def execute(args: argparse.Namespace) -> dict[str, Any]:
    if getattr(args, "preflight_only", False):
        return preview(args)
    cases, digest, settings, registry = prepare(args)
    if args.allow_live_llm and settings.llm_provider == "fake":
        raise ValueError("Select a real provider before using --allow-live-llm")
    preflight = live_preflight(args, settings, len(cases)) if args.allow_live_llm else None
    # Avoid invisible SDK retries in experiments. Logical calls still are not invoices.
    if args.allow_live_llm:
        settings = settings.model_copy(update={"llm_max_retries": 0})
    client = build_llm(settings)
    rows = []
    try:
        for case in cases:
            for arm in ARMS:
                rows.append(await run_case(case, arm, client, registry, settings,
                                           quality_review=args.quality_review))
    finally:
        await client.aclose()
    manifest = generation_manifest(rows) if args.allow_live_llm else []
    return {
        "schema_version": 1, "dataset_sha256": digest, "revision": args.revision,
        "mode": "live_llm" if args.allow_live_llm else "offline_fake",
        "provider": client.provider, "llm_model": client.model,
        "quality_review": args.quality_review, "cases": len(cases),
        "live_preflight": preflight,
        "selection": selection_details(cases, args),
        "settings": {"llm_max_attempts": settings.llm_max_attempts, "llm_max_retries": settings.llm_max_retries,
                     "plan_timeout_s": settings.plan_timeout_s, "plan_max_llm_calls": settings.plan_max_llm_calls,
                     "plan_max_output_tokens": settings.plan_max_output_tokens},
        "model_specs": [spec.model_dump(mode="json") for spec in registry.list()],
        "summary": summarize(rows), "rows": rows,
        "generation_manifest": manifest,
        "video_generation_performed": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("evaluation/datasets/baseline.jsonl"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--case-id", action="append", help="Select a dataset case; repeat for multiple cases")
    parser.add_argument("--matched-only", action="store_true", help="Select eligible positive single-clip text cases")
    parser.add_argument("--revision", required=True, help="Git revision for provenance")
    parser.add_argument("--quality-review", choices=("off", "auto", "always"), default="off")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--allow-live-llm", action="store_true", help="Explicitly allow billable LLM calls")
    mode.add_argument("--preflight-only", action="store_true", help="Preview selection and required caps without calls")
    parser.add_argument("--max-live-calls", type=int, help="Approve worst-case logical call count")
    parser.add_argument("--max-live-output-tokens", type=int, help="Approve worst-case requested output allowance")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.case_id and args.limit is not None:
        parser.error("Use either --case-id or --limit")
    if (args.allow_live_llm or args.preflight_only) and args.limit is None and not args.case_id:
        parser.error("Live runs and preflight require an explicit --limit or --case-id")
    if args.preflight_only:
        if args.output is not None:
            parser.error("Preflight prints JSON to stdout; omit --output")
        print(json.dumps(preview(args), indent=2))
        return
    if args.output is None:
        parser.error("--output is required for benchmark execution")
    # Reserve the destination before making billable calls; never overwrite an existing report.
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        report = asyncio.run(execute(args))
        json.dump(report, out, indent=2, ensure_ascii=False)
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
