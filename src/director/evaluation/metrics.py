"""Technical metrics only; never infer video quality from prompt shape."""
from __future__ import annotations

import math
from collections import defaultdict
from statistics import mean
from typing import Any

from director.domain.enums import GenerationMode
from director.domain.models import PromptPlan
from director.models.spec import ModelSpec


def check_plan(plan: PromptPlan, spec: ModelSpec) -> dict[str, bool]:
    shots = plan.treatment.all_shots
    prompts = plan.prompts
    by_index = {shot.index: shot for shot in shots}
    assets = {a.id: a for a in plan.request.assets}
    required = {str(a.url) for a in assets.values() if a.kind == "image" and a.role in
                {"product", "character", "logo", "first_frame", "last_frame"}}
    sent: set[str] = set()
    valid_payload = bool(prompts)
    for p in prompts:
        payload = p.gateway_payload
        urls = ([payload["image_url"]] if "image_url" in payload else []) + payload.get("images_list", [])
        sent.update(urls)
        mode = p.mode
        mode_count_ok = (
            (mode == GenerationMode.TEXT_TO_VIDEO and not urls)
            or (mode == GenerationMode.IMAGE_TO_VIDEO and len(urls) == 1 and "image_url" in payload)
            or (mode == GenerationMode.FIRST_LAST_FRAME and len(urls) == 2 and "image_url" in payload)
            or (mode == GenerationMode.REFERENCE_TO_VIDEO and 1 <= len(urls) <= spec.max_reference_images
                and "image_url" not in payload)
        )
        valid_payload &= (
            mode_count_ok and p.model_id == spec.id and p.mode in spec.endpoints
            and spec.endpoints.get(p.mode) == p.endpoint
            and payload.get("prompt") == p.prompt and payload.get("duration") == p.duration_seconds
            and payload.get("aspect_ratio") == plan.params.aspect_ratio.value
            and payload.get("resolution") == plan.params.resolution
            and payload.get("generate_audio") == plan.params.generate_audio
            and plan.params.aspect_ratio in spec.aspect_ratios and plan.params.resolution in spec.resolutions
            and all(url in {str(a.url) for a in assets.values()} for url in urls)
        )
    return {
        "timeline_valid": bool(shots) and sum(s.duration_seconds for s in shots) == plan.params.duration_seconds
        and sum(p.duration_seconds for p in prompts) == plan.params.duration_seconds
        and [p.shot_index for p in prompts] == [s.index for s in shots]
        and all(p.shot_index in by_index and by_index[p.shot_index].duration_seconds == p.duration_seconds
                and spec.min_duration <= p.duration_seconds <= spec.max_duration for p in prompts),
        "prompt_valid": bool(prompts) and all(
            0 < len(p.prompt) <= spec.max_prompt_chars and "[[asset:" not in p.prompt for p in prompts
        ),
        "internal_payload_valid": bool(valid_payload),
        "required_image_urls_present": required <= sent,
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[row["arm"]].append(row)
    result = {}
    for arm, items in groups.items():
        attempted = [r for r in items if r["status"] != "skipped"]
        success = [r for r in attempted if r["status"] == "success"]
        latencies = sorted(r["latency_ms"] for r in attempted)
        checks = [r["checks"] for r in success if r.get("checks")]
        expected = [r for r in attempted if r.get("expectation_met") is not None]
        reported = [r["provider_usage"] for r in attempted if r.get("provider_usage")]
        usage_rows = [u for u in reported if u["responses_with_usage"] > 0]
        result[arm] = {
            "cases": len(items),
            "attempted": len(attempted),
            "successful": len(success),
            "rejected_or_failed": len(attempted) - len(success),
            "skipped": len(items) - len(attempted),
            "success_rate": len(success) / len(attempted) if attempted else None,
            "technical_checks": {
                name: {"passed": sum(bool(c.get(name)) for c in checks), "evaluated": len(checks)}
                for name in sorted({key for c in checks for key in c})
            },
            "expectations_met": sum(r["expectation_met"] for r in expected),
            "expectations_evaluated": len(expected),
            "mean_latency_ms": round(mean(latencies), 2) if latencies else None,
            "p95_latency_ms": latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None,
            "logical_calls": sum(r.get("logical_calls", 0) for r in attempted),
            "requested_output_tokens": sum(r.get("requested_output_tokens", 0) for r in attempted),
            "provider_reported_usage": {
                "responses_with_usage": sum(u["responses_with_usage"] for u in reported),
                "logical_calls": sum(r.get("logical_calls", 0) for r in attempted),
                "input_tokens": sum(u["input_tokens"] for u in usage_rows) if usage_rows else None,
                "output_tokens": sum(u["output_tokens"] for u in usage_rows) if usage_rows else None,
            },
        }
    return result
