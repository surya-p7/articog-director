"""Offline capability audit and synthetic Gateway conformance fixtures.

Provider documentation is not a Gateway contract. This module never submits jobs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pydantic import Field

from director.domain.enums import AssetUsage, GenerationMode
from director.domain.models import (
    Asset,
    AssetBinding,
    ResolvedParams,
    ShotV2,
    StrictBase,
    StyleBible,
    Treatment,
)
from director.models.compilers.base import CompileContext
from director.models.registry import ModelRegistry, build_default_registry


class ProviderModelEvidence(StrictBase):
    provider_model: str
    max_duration: int = Field(gt=0)
    resolutions: list[str]
    max_reference_images: int = Field(ge=0)
    modes: list[GenerationMode]
    additional_features: list[str]


class ProviderEvidence(StrictBase):
    as_of: str
    evidence_type: str
    sources: list[str] = Field(min_length=1)
    models: list[ProviderModelEvidence] = Field(min_length=1)
    limitations: str


class GatewayRouteEvidence(StrictBase):
    """Reported Gateway implementation contract, not inferred from provider docs."""

    path: str
    provider_model: str
    mode: GenerationMode
    required_payload_fields: list[str]
    accepted_payload_fields: list[str]
    min_duration: int = Field(gt=0)
    max_duration: int = Field(gt=0)
    resolutions: list[str]
    max_reference_images: int = Field(ge=0)


class GatewayEvidence(StrictBase):
    revision: str = Field(min_length=1)
    source: str = Field(min_length=1)
    routes: list[GatewayRouteEvidence]


def provider_gaps(registry: ModelRegistry, evidence: ProviderEvidence) -> list[dict[str, Any]]:
    models = {m.provider_model: m for m in evidence.models}
    if len(models) != len(evidence.models):
        raise ValueError("Duplicate provider evidence model")
    rows = []
    for spec in registry.list():
        doc = models.get(spec.provider_model)
        if doc is None:
            rows.append({"model_id": spec.id, "status": "no_documentation_evidence"})
            continue
        rows.append({
            "model_id": spec.id,
            "provider_model": spec.provider_model,
            "status": "documentation_only",
            "registered_max_duration": spec.max_duration,
            "documented_max_duration": doc.max_duration,
            "registered_reference_images": spec.max_reference_images,
            "documented_reference_images": doc.max_reference_images,
            "documented_unregistered_modes": sorted(set(doc.modes) - set(spec.endpoints)),
            "documented_unregistered_resolutions": sorted(set(doc.resolutions) - set(spec.resolutions)),
            "registered_modes_absent_from_evidence": sorted(set(spec.endpoints) - set(doc.modes)),
            "registered_resolutions_absent_from_evidence": sorted(set(spec.resolutions) - set(doc.resolutions)),
            "additional_documented_features": doc.additional_features,
        })
    return rows


def gateway_fixtures(registry: ModelRegistry) -> list[dict[str, Any]]:
    """Exercise the current compiler for every registered mode, without a provider."""
    fixtures = []
    for spec in registry.list():
        for mode in spec.endpoints:
            usages = {
                GenerationMode.TEXT_TO_VIDEO: [],
                GenerationMode.IMAGE_TO_VIDEO: [AssetUsage.FIRST_FRAME],
                GenerationMode.FIRST_LAST_FRAME: [AssetUsage.FIRST_FRAME, AssetUsage.LAST_FRAME],
                GenerationMode.REFERENCE_TO_VIDEO: [AssetUsage.REFERENCE],
            }[mode]
            assets = {
                f"image{i}": Asset(id=f"image{i}", url=f"https://benchmark.invalid/image{i}.png")
                for i, _ in enumerate(usages, 1)
            }
            bindings = [
                AssetBinding(asset_id=asset_id, usage=usage)
                for asset_id, usage in zip(assets, usages, strict=True)
            ]
            params = ResolvedParams(
                target_model=spec.id, duration_seconds=spec.min_duration,
                aspect_ratio=spec.default_aspect_ratio, resolution=spec.default_resolution,
                generate_audio=spec.supports_audio,
            )
            shot = ShotV2(
                index=1, scene_index=1, duration_seconds=params.duration_seconds,
                description="A stationary ceramic mug on a plain table.",
                camera="Static close-up", bindings=bindings, asset_ids=list(assets),
            )
            context = CompileContext(
                spec=spec, params=params, assets=assets,
                treatment=Treatment(logline="Contract fixture", style=StyleBible(visual_style="Natural light"), scenes=[]),
            )
            prompt = registry.compiler_for(spec).compile_shot(shot, context)
            if prompt.mode != mode:
                raise ValueError("Fixture did not exercise the intended registered mode")
            fixtures.append({
                "model_id": spec.id, "provider_model": spec.provider_model, "mode": mode.value,
                "method": "POST", "path": f"/api/v1/{prompt.endpoint}",
                "payload": prompt.gateway_payload,
                "synthetic_only": True,
            })
    return fixtures


def compare_gateway(
    registry: ModelRegistry, fixtures: list[dict[str, Any]], evidence: GatewayEvidence | None
) -> list[dict[str, Any]]:
    routes = {route.path: route for route in evidence.routes} if evidence else {}
    if evidence and len(routes) != len(evidence.routes):
        raise ValueError("Duplicate Gateway evidence route")
    result = []
    for fixture in fixtures:
        spec = registry.get(fixture["model_id"])
        route = routes.get(fixture["path"])
        if route is None:
            result.append({"path": fixture["path"], "status": "unverified", "issues": ["No route evidence supplied"]})
            continue
        keys = set(fixture["payload"])
        issues = []
        if route.provider_model != fixture["provider_model"] or route.mode != fixture["mode"]:
            issues.append("Provider model or generation mode mismatch")
        if not set(route.required_payload_fields) <= keys:
            issues.append("Compiler payload missing Gateway-required fields")
        if not keys <= set(route.accepted_payload_fields):
            issues.append("Compiler sends fields absent from Gateway contract")
        if route.min_duration > spec.min_duration or route.max_duration < spec.max_duration:
            issues.append("Registered duration range exceeds Gateway range")
        if not set(spec.resolutions) <= set(route.resolutions):
            issues.append("Registered resolution exceeds Gateway support")
        if fixture["mode"] == GenerationMode.REFERENCE_TO_VIDEO and route.max_reference_images < spec.max_reference_images:
            issues.append("Registered reference count exceeds Gateway limit")
        result.append({
            "path": fixture["path"], "status": "mismatch" if issues else "matches_supplied_evidence",
            "issues": issues,
        })
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider-evidence", type=Path, default=Path("evaluation/contracts/byteplus-2026-12-06.json"))
    parser.add_argument("--gateway-evidence", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    registry = build_default_registry()
    provider = ProviderEvidence.model_validate_json(args.provider_evidence.read_text())
    gateway = GatewayEvidence.model_validate_json(args.gateway_evidence.read_text()) if args.gateway_evidence else None
    fixtures = gateway_fixtures(registry)
    report = {
        "provider_evidence": provider.model_dump(mode="json"),
        "provider_gaps": provider_gaps(registry, provider),
        "gateway_source": {"revision": gateway.revision, "source": gateway.source} if gateway else None,
        "gateway_comparison": compare_gateway(registry, fixtures, gateway),
        "fixtures": fixtures,
        "live_verification_performed": False,
        "dispatch_authorized": False,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
    print(json.dumps(report["gateway_comparison"], indent=2))


if __name__ == "__main__":
    main()
