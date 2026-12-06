from __future__ import annotations

from director.domain.enums import PLATFORM_DEFAULT_RATIO
from director.domain.models import IdeaRequest, ResolvedParams
from director.models.spec import ModelSpec


def resolve_params(
    request: IdeaRequest,
    spec: ModelSpec,
    *,
    suggested_duration: int | None,
    default_duration: int,
    max_duration: int,
    warnings: list[str],
) -> ResolvedParams:
    """Deterministic choices the LLM should not make: ratio, resolution, runtime, audio."""
    ratio = request.aspect_ratio or PLATFORM_DEFAULT_RATIO[request.platform]
    if ratio not in spec.aspect_ratios:
        warnings.append(
            f"{spec.display_name} does not support {ratio.value}; using {spec.default_aspect_ratio.value}."
        )
        ratio = spec.default_aspect_ratio

    resolution = (request.resolution or spec.default_resolution).lower()
    if resolution not in spec.resolutions:
        warnings.append(
            f"{spec.display_name} does not support {resolution}; using {spec.default_resolution}."
        )
        resolution = spec.default_resolution

    duration = request.duration_seconds or suggested_duration or default_duration
    bounded = min(max(duration, spec.min_duration), max_duration)
    if bounded != duration:
        warnings.append(f"Runtime adjusted from {duration}s to {bounded}s to fit limits.")

    return ResolvedParams(
        target_model=spec.id,
        duration_seconds=bounded,
        aspect_ratio=ratio,
        resolution=resolution,
        generate_audio=request.generate_audio and spec.supports_audio,
    )
