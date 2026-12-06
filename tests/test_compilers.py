from director.domain.enums import AssetUsage, GenerationMode
from director.domain.models import (
    Asset,
    AssetBinding,
    IdeaRequest,
    ResolvedParams,
    Shot,
    StyleBible,
    Treatment,
)
from director.models.compilers.base import CompileContext
from director.models.registry import build_default_registry


def ctx(model_id: str, assets: list[Asset]) -> tuple[CompileContext, object]:
    reg = build_default_registry()
    spec = reg.get(model_id)
    shot_style = StyleBible(visual_style="Cinematic look", color_palette=["teal"])
    treatment = Treatment(logline="l", style=shot_style, scenes=[])
    params = ResolvedParams(
        target_model=model_id, duration_seconds=8, aspect_ratio="16:9", resolution="720p", generate_audio=True
    )
    return CompileContext(
        spec=spec, params=params, treatment=treatment, assets={a.id: a for a in assets}
    ), reg.compiler_for(spec)


def asset(i: str, label: str = "thing") -> Asset:
    return Asset(id=i, url=f"https://x.test/{i}.png", label=label, description=f"{label} description")


def shot(bindings, duration=6, desc="A hand lifts [[asset:a]] slowly") -> Shot:
    return Shot(
        index=1,
        scene_index=1,
        duration_seconds=duration,
        description=desc,
        camera="close-up",
        bindings=bindings,
    )


def test_text_only_when_no_assets():
    c, comp = ctx("seedance-2.5", [])
    out = comp.compile_shot(shot([], desc="A quiet street at dawn"), c)
    assert out.mode == GenerationMode.TEXT_TO_VIDEO.value
    assert "image_url" not in out.gateway_payload


def test_frames_win_over_references_on_seedance_with_warning():
    c, comp = ctx("seedance-2.0", [asset("a"), asset("b"), asset("r", "mug")])
    bindings = [
        AssetBinding(asset_id="a", usage=AssetUsage.FIRST_FRAME),
        AssetBinding(asset_id="b", usage=AssetUsage.LAST_FRAME),
        AssetBinding(asset_id="r", usage=AssetUsage.REFERENCE),
    ]
    out = comp.compile_shot(shot(bindings), c)
    assert out.mode == GenerationMode.FIRST_LAST_FRAME.value
    assert out.gateway_payload["images_list"] == ["https://x.test/b.png"]
    assert any("cannot combine" in w for w in out.warnings)
    assert "mug description" in out.prompt  # dropped asset still informs the prompt


def test_last_frame_without_first_is_ignored():
    c, comp = ctx("seedance-2.0", [asset("b")])
    out = comp.compile_shot(shot([AssetBinding(asset_id="b", usage=AssetUsage.LAST_FRAME)]), c)
    assert out.mode == GenerationMode.TEXT_TO_VIDEO.value
    assert any("needs a first frame" in w for w in out.warnings)


def test_reference_cap_and_duration_clamp():
    assets = [asset(f"r{i}") for i in range(12)]
    c, comp = ctx("seedance-2.0", assets)
    bindings = [AssetBinding(asset_id=a.id, usage=AssetUsage.REFERENCE) for a in assets]
    out = comp.compile_shot(shot(bindings, duration=30, desc="Group of [[asset:r0]]"), c)
    assert len(out.gateway_payload["images_list"]) == 9
    assert out.duration_seconds == 15
    assert any("extras were dropped" in w for w in out.warnings)


def test_prompt_is_trimmed_to_model_limit():
    c, comp = ctx("seedance-2.5", [])
    out = comp.compile_shot(shot([], desc="A long sentence. " * 400), c)
    assert len(out.prompt) <= c.spec.max_prompt_chars
    assert any("shortened" in w for w in out.warnings)


def test_request_model_rejects_duplicate_asset_ids():
    import pytest

    with pytest.raises(ValueError):
        IdeaRequest(idea="abc def", assets=[asset("a").model_dump(), asset("a").model_dump()])
