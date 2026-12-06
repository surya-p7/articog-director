import pytest

from director.core.errors import PlanInvalid
from director.domain.models import Asset, AssetBinding, ShotV2
from director.models.compilers.segments import PromptSegment, fit_segments
from tests.test_compilers import ctx
from tests.test_templates_v2 import RecordingLLM, engine


def test_budget_keeps_required_segments():
    warnings = []
    result = fit_segments(
        [PromptSegment("decorative words", priority=1), PromptSegment("required", required=True)],
        8,
        warnings,
    )
    assert result == "required"
    assert warnings


def test_budget_rejects_unfit_required_content():
    with pytest.raises(PlanInvalid, match="budget"):
        fit_segments([PromptSegment("mandatory", required=True)], 3, [])


def test_structured_fields_reach_prompt():
    c, compiler = ctx("seedance-2.0", [])
    shot = ShotV2(
        index=1, scene_index=1, duration_seconds=8, description="A bottle on a table",
        camera="static", temporal_direction={"opening": "Dark", "progression": "Light rises", "ending": "Lit"},
        constraints=[{"instruction": "Preserve bottle shape"}],
    )
    result = compiler.compile_shot(shot, c)
    assert "Progression: Light rises" in result.prompt
    assert "Preserve bottle shape" in result.prompt
    assert result.gateway_payload["prompt"] == result.prompt


def test_unknown_token_rejected():
    c, compiler = ctx("seedance-2.0", [])
    shot = ShotV2(index=1, scene_index=1, duration_seconds=8,
                  description="A hand lifts [[asset:missing]]", camera="static")
    with pytest.raises(PlanInvalid, match="asset token"):
        compiler.compile_shot(shot, c)


def test_required_reference_cannot_degrade():
    asset = Asset(id="a", url="https://x.test/a.png", role="product")
    c, compiler = ctx("seedance-2.5", [asset])
    shot = ShotV2(index=1, scene_index=1, duration_seconds=8, description="A product stands still",
                  camera="static", bindings=[AssetBinding(asset_id="a", usage="reference")])
    with pytest.raises(PlanInvalid, match="required"):
        compiler.compile_shot(shot, c)


def test_last_frame_only_rejected():
    asset = Asset(id="a", url="https://x.test/a.png", role="last_frame")
    c, compiler = ctx("seedance-2.0", [asset])
    shot = ShotV2(index=1, scene_index=1, duration_seconds=8, description="A product stands still",
                  camera="static", bindings=[AssetBinding(asset_id="a", usage="last_frame")])
    with pytest.raises(PlanInvalid, match="Last-frame"):
        compiler.compile_shot(shot, c)


async def test_incompatible_recompile_does_not_drop_required_asset(idea_model):
    e = engine(RecordingLLM(), "v2")
    plan = await e.create_plan(idea_model.model_copy(update={"target_model": "seedance-2.0"}))
    with pytest.raises(PlanInvalid, match="required"):
        await e.recompile(plan, "seedance-2.5")
