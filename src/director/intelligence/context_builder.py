"""Deterministic, metadata-only context enrichment; no retrieval service or LLM calls."""
from __future__ import annotations

from typing import Any

from director.domain.creative import ContentType
from director.domain.models import AssetObservation, IdeaRequest
from director.intelligence.creative_profiles import PLAYBOOKS
from director.models.prompt_profile import ModelPromptProfile
from director.models.spec import ModelSpec


def request_context(request: IdeaRequest, observations: list[AssetObservation] | None = None) -> dict[str, Any]:
    # Do not send signed URLs or pretend to inspect pixels.
    data = request.model_dump(mode="json", exclude={"assets"}) | {
        "assets": [
            asset.model_dump(mode="json", exclude={"url"}) for asset in request.assets
        ]
    }
    if observations:
        data["visual_observations"] = [o.model_dump(mode="json") for o in observations]
    return data


def capability_context(spec: ModelSpec) -> dict[str, Any]:
    return {
        "model_id": spec.id,
        "display_name": spec.display_name,
        "registered_modes": [mode.value for mode in spec.endpoints],
        "min_shot_seconds": spec.min_duration,
        "max_shot_seconds": spec.max_duration,
        "aspect_ratios": [ratio.value for ratio in spec.aspect_ratios],
        "resolutions": list(spec.resolutions),
        "supports_audio": spec.supports_audio,
        "max_reference_images": spec.max_reference_images,
        "allows_frames_with_references": spec.allows_frames_with_references,
        "max_prompt_chars": spec.max_prompt_chars,
        "status": "internal registry; provider contract not independently verified",
    }


def planning_context(
    spec: ModelSpec, profile: ModelPromptProfile, content_type: ContentType
) -> dict[str, Any]:
    if profile.model_id != spec.id:
        raise ValueError("Prompt profile does not match target model")
    return {
        "capabilities": capability_context(spec),
        "prompt_profile": profile.model_dump(mode="json"),
        "creative_playbook": {"id": content_type.value, "guidance": PLAYBOOKS[content_type]},
    }
