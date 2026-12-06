import pytest
from pydantic import ValidationError

from director.domain.creative import CreativeBriefV2, ShotDraftV2, TreatmentDraftV2
from director.domain.models import Brief, ShotDraft


def test_legacy_brief_can_be_read_by_v2():
    old = Brief(
        goal="Show a product", audience="Adults", tone=["warm"], key_message="Quality",
        subject="Bottle", setting="Studio",
    )
    new = CreativeBriefV2.model_validate(old.model_dump())
    assert new.content_type == "general"
    assert Brief.model_validate(new.model_dump()) == old


def test_legacy_shot_can_be_read_by_v2():
    old = ShotDraft(duration_seconds=8, description="A bottle on a table", camera="static")
    new = ShotDraftV2.model_validate(old.model_dump())
    assert new.temporal_direction is None
    assert ShotDraft.model_validate(new.model_dump()) == old


def test_nested_creative_direction_survives_roundtrip():
    shot = ShotDraftV2(
        duration_seconds=8,
        description="A bottle on a table",
        camera="static",
        temporal_direction={"opening": "Dark", "progression": "Light rises", "ending": "Lit"},
        constraints=[{"instruction": "Preserve bottle shape", "required": True}],
    )
    draft = TreatmentDraftV2.model_validate({
        "logline": "Reveal", "style": {"visual_style": "Commercial"},
        "scenes": [{"title": "Reveal", "purpose": "Show bottle", "shots": [shot.model_dump()]}],
    })
    restored = TreatmentDraftV2.model_validate_json(draft.model_dump_json())
    assert restored == draft
    assert restored.scenes[0].shots[0].constraints[0].required


def test_temporal_direction_requires_complete_nonempty_states():
    with pytest.raises(ValidationError):
        ShotDraftV2(
            duration_seconds=8,
            description="A bottle on a table",
            camera="static",
            temporal_direction={"opening": "", "progression": "Light rises", "ending": "Lit"},
        )
