import pytest
from pydantic import ValidationError

from director.domain.enums import GenerationMode
from director.models.prompt_profile import EvidenceStatus, Guidance, ModeGuidance, ModelPromptProfile
from director.models.registry import build_default_registry


def test_profiles_match_current_registry_modes():
    registry = build_default_registry()
    for spec in registry.list():
        profile = registry.profile_for(spec.id, "1.0.0")
        assert profile.model_id == spec.id
        assert all(item.mode in spec.endpoints for item in profile.modes)
        assert all(
            rule.evidence == EvidenceStatus.INTERNAL_BASELINE
            for item in profile.modes for rule in item.instructions
        )


def test_reference_guidance_is_mode_specific():
    profile = build_default_registry().profile_for("seedance-2.0", "1.0.0")
    assert profile.guidance_for(GenerationMode.REFERENCE_TO_VIDEO)
    assert not profile.guidance_for(GenerationMode.TEXT_TO_VIDEO)


def test_profile_rejects_unsupported_mode():
    registry = build_default_registry()
    profile = ModelPromptProfile(
        model_id="seedance-2.5",
        version="2.0.0",
        modes=(ModeGuidance(mode=GenerationMode.REFERENCE_TO_VIDEO),),
    )
    with pytest.raises(ValueError, match="not supported"):
        registry.register_profile(profile)


def test_profile_version_cannot_be_overwritten():
    registry = build_default_registry()
    profile = registry.profile_for("seedance-2.0", "1.0.0")
    with pytest.raises(ValueError, match="already registered"):
        registry.register_profile(profile)


def test_verified_guidance_requires_sources():
    with pytest.raises(ValidationError):
        Guidance(text="A claim", evidence=EvidenceStatus.VERIFIED)


def test_profile_is_frozen():
    profile = build_default_registry().profile_for("seedance-2.0", "1.0.0")
    with pytest.raises(ValidationError):
        profile.version = "2.0.0"
