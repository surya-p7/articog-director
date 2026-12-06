from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from director.domain.enums import AspectRatio, GenerationMode


class ModelSpec(BaseModel):
    """Capabilities of one video model. The single source of truth the engine plans against."""

    model_config = ConfigDict(frozen=True)

    id: str  # our canonical id, e.g. "seedance-2.5"
    display_name: str
    provider: str
    provider_model: str
    min_duration: int
    max_duration: int
    aspect_ratios: tuple[AspectRatio, ...]
    default_aspect_ratio: AspectRatio = AspectRatio.LANDSCAPE
    resolutions: tuple[str, ...]
    default_resolution: str
    supports_audio: bool = True
    max_reference_images: int = 0
    allows_frames_with_references: bool = False
    max_prompt_chars: int = 2000
    # Which gateway endpoint serves each generation mode this model supports.
    endpoints: dict[GenerationMode, str]
    compiler: str  # key of the PromptCompiler used for this model
