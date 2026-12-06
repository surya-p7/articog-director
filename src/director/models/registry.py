from __future__ import annotations

from director.core.errors import UnsupportedModel
from director.domain.enums import AspectRatio, GenerationMode
from director.models.compilers.base import BaseVideoCompiler
from director.models.compilers.seedance import SeedanceCompiler
from director.models.profiles.seedance import SEEDANCE_2_0, SEEDANCE_2_5
from director.models.prompt_profile import ModelPromptProfile
from director.models.spec import ModelSpec


class ModelRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ModelSpec] = {}
        self._compilers: dict[str, BaseVideoCompiler] = {}
        self._profiles: dict[tuple[str, str], ModelPromptProfile] = {}

    def register_compiler(self, key: str, compiler: BaseVideoCompiler) -> None:
        self._compilers[key] = compiler

    def register(self, spec: ModelSpec) -> None:
        if spec.compiler not in self._compilers:
            raise ValueError(f"Compiler '{spec.compiler}' is not registered")
        self._specs[spec.id] = spec

    def get(self, model_id: str) -> ModelSpec:
        try:
            return self._specs[model_id]
        except KeyError:
            raise UnsupportedModel(
                f"Unknown model '{model_id}'.", details={"available": sorted(self._specs)}
            ) from None

    def register_profile(self, profile: ModelPromptProfile) -> None:
        spec = self.get(profile.model_id)
        if any(item.mode not in spec.endpoints for item in profile.modes):
            raise ValueError("Prompt profile contains a mode not supported by ModelSpec")
        key = (profile.model_id, profile.version)
        if key in self._profiles:
            raise ValueError("Prompt profile version already registered")
        self._profiles[key] = profile

    def profile_for(self, model_id: str, version: str) -> ModelPromptProfile:
        return self._profiles[(model_id, version)]

    def compiler_for(self, spec: ModelSpec) -> BaseVideoCompiler:
        return self._compilers[spec.compiler]

    def list(self) -> list[ModelSpec]:
        return list(self._specs.values())


_SEEDANCE_RATIOS = (
    AspectRatio.LANDSCAPE, AspectRatio.PORTRAIT, AspectRatio.SQUARE,
    AspectRatio.CLASSIC, AspectRatio.TALL, AspectRatio.ULTRAWIDE,
)  # fmt: skip


def build_default_registry() -> ModelRegistry:
    """Limits below come from the build guide where stated; durations and reference counts are
    best-known values and MUST be verified against BytePlus docs before launch (see README)."""
    registry = ModelRegistry()
    registry.register_compiler("seedance", SeedanceCompiler())

    registry.register(
        ModelSpec(
            id="seedance-2.5",
            display_name="Seedance 2.5",
            provider="seedance",
            provider_model="dreamina-seedance-2-5-260628",
            min_duration=4,
            max_duration=15,
            aspect_ratios=_SEEDANCE_RATIOS,
            resolutions=("480p", "720p", "1080p"),  # no 4K on 2.5 (guide, Phase 5)
            default_resolution="720p",
            max_reference_images=0,
            endpoints={
                GenerationMode.TEXT_TO_VIDEO: "seedance-2.5-text-to-video",
                GenerationMode.IMAGE_TO_VIDEO: "seedance-2.5-image-to-video",
            },
            compiler="seedance",
        )
    )
    registry.register(
        ModelSpec(
            id="seedance-2.0",
            display_name="Seedance 2.0",
            provider="seedance",
            provider_model="dreamina-seedance-2-0-260128",
            min_duration=4,
            max_duration=15,
            aspect_ratios=_SEEDANCE_RATIOS,
            resolutions=("480p", "720p", "1080p", "4k"),
            default_resolution="720p",
            max_reference_images=9,
            endpoints={
                GenerationMode.TEXT_TO_VIDEO: "seedance-v2.0-t2v",
                GenerationMode.FIRST_LAST_FRAME: "seedance-2-first-last-frame",
                GenerationMode.REFERENCE_TO_VIDEO: "seedance-2-omni-reference",
            },
            compiler="seedance",
        )
    )
    registry.register_profile(SEEDANCE_2_0)
    registry.register_profile(SEEDANCE_2_5)
    return registry
