from pathlib import Path

from director.evaluation.contracts import (
    GatewayEvidence,
    ProviderEvidence,
    compare_gateway,
    gateway_fixtures,
    provider_gaps,
)
from director.models.registry import build_default_registry

EVIDENCE = Path(__file__).parents[1] / "evaluation/contracts/byteplus-2026-12-06.json"


def test_documented_capabilities_do_not_expand_registry():
    registry = build_default_registry()
    evidence = ProviderEvidence.model_validate_json(EVIDENCE.read_text())
    rows = {row["model_id"]: row for row in provider_gaps(registry, evidence)}
    assert rows["seedance-2.5"]["documented_max_duration"] == 30
    assert rows["seedance-2.5"]["registered_max_duration"] == 15
    assert "reference_to_video" in rows["seedance-2.5"]["documented_unregistered_modes"]
    assert "image_to_video" in rows["seedance-2.0"]["documented_unregistered_modes"]
    assert registry.get("seedance-2.5").max_reference_images == 0


def test_fixtures_cover_all_registered_routes_and_stay_synthetic():
    registry = build_default_registry()
    fixtures = gateway_fixtures(registry)
    assert len(fixtures) == sum(len(spec.endpoints) for spec in registry.list()) == 5
    assert all(f["synthetic_only"] for f in fixtures)
    assert all(f["method"] == "POST" for f in fixtures)
    assert {f["mode"] for f in fixtures} == {
        "text_to_video", "image_to_video", "first_last_frame", "reference_to_video"
    }


def test_no_gateway_evidence_means_unverified():
    registry = build_default_registry()
    result = compare_gateway(registry, gateway_fixtures(registry), None)
    assert all(row["status"] == "unverified" for row in result)


def test_gateway_reports_mismatch_not_live_certification():
    registry = build_default_registry()
    fixtures = gateway_fixtures(registry)
    fixture = fixtures[0]
    spec = registry.get(fixture["model_id"])
    route = {
        "path": fixture["path"], "provider_model": fixture["provider_model"], "mode": fixture["mode"],
        "required_payload_fields": list(fixture["payload"]),
        "accepted_payload_fields": list(fixture["payload"]),
        "min_duration": spec.min_duration, "max_duration": spec.max_duration,
        "resolutions": list(spec.resolutions), "max_reference_images": spec.max_reference_images,
    }
    evidence = GatewayEvidence(revision="synthetic-test", source="test fixture", routes=[route])
    result = compare_gateway(registry, fixtures, evidence)
    assert result[0]["status"] == "matches_supplied_evidence"
    assert all(row["status"] == "unverified" for row in result[1:])
    route["max_duration"] = spec.min_duration
    route["required_payload_fields"] = ["new_required_field"]
    evidence = GatewayEvidence(revision="synthetic-test", source="test fixture", routes=[route])
    result = compare_gateway(registry, fixtures, evidence)
    assert result[0]["status"] == "mismatch"
    assert len(result[0]["issues"]) == 2
