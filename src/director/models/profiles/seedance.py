"""Profiles describe current Director conventions, not verified provider guarantees."""
from director.domain.enums import GenerationMode
from director.models.prompt_profile import EvidenceStatus, Guidance, ModelPromptProfile, ModeGuidance


def _baseline(text: str) -> Guidance:
    return Guidance(
        text=text,
        evidence=EvidenceStatus.INTERNAL_BASELINE,
        sources=("src/director/models/compilers/seedance.py", "src/director/models/registry.py"),
    )


SEEDANCE_2_0 = ModelPromptProfile(
    model_id="seedance-2.0",
    version="1.0.0",
    modes=(
        ModeGuidance(
            mode=GenerationMode.REFERENCE_TO_VIDEO,
            instructions=(_baseline("Current compiler maps ordered reference images to @ImageN tags."),),
        ),
        ModeGuidance(
            mode=GenerationMode.FIRST_LAST_FRAME,
            instructions=(_baseline("Current compiler describes motion between supplied boundary frames."),),
        ),
    ),
)

SEEDANCE_2_5 = ModelPromptProfile(
    model_id="seedance-2.5",
    version="1.0.0",
    modes=(
        ModeGuidance(
            mode=GenerationMode.IMAGE_TO_VIDEO,
            instructions=(_baseline("Current compiler directs animation from the supplied first frame."),),
        ),
    ),
)
