from director.core.config import Settings
from director.domain.enums import GenerationMode
from director.domain.models import IdeaRequest
from director.engine.engine import PromptEngine
from director.llm.fake import FakeLLMClient
from director.models.registry import build_default_registry
from director.prompts.templates import PromptTemplates
from tests.conftest import make_asset


def engine() -> PromptEngine:
    settings = Settings(_env_file=None, env="test")
    return PromptEngine(
        llm=FakeLLMClient(),
        templates=PromptTemplates("v1"),
        registry=build_default_registry(),
        settings=settings,
    )


async def test_full_plan_respects_runtime_and_model_limits(idea_model):
    plan = await engine().create_plan(idea_model)
    shots = plan.treatment.all_shots
    assert sum(s.duration_seconds for s in shots) == 20
    assert all(4 <= p.duration_seconds <= 15 for p in plan.prompts)
    assert [p.shot_index for p in plan.prompts] == [s.index for s in shots]
    assert plan.params.aspect_ratio.value == "9:16"  # tiktok default
    for p in plan.prompts:
        assert p.gateway_payload["aspect_ratio"] == "9:16"
        assert p.gateway_payload["prompt"] == p.prompt


async def test_asset_tokens_never_leak_into_prompts(idea_model):
    plan = await engine().create_plan(idea_model)
    assert all("[[asset:" not in p.prompt for p in plan.prompts)
    assert any("our cold brew can" in p.prompt for p in plan.prompts)


async def test_seedance_2_0_uses_reference_mode_with_image_tags(idea):
    idea["target_model"] = "seedance-2.0"
    plan = await engine().create_plan(IdeaRequest.model_validate(idea))
    first = plan.prompts[0]
    assert first.mode == GenerationMode.REFERENCE_TO_VIDEO.value
    assert first.endpoint == "seedance-2-omni-reference"
    assert "@Image1" in first.prompt
    assert first.gateway_payload["images_list"] == ["https://files.articog.in/can1.png"]


async def test_first_and_last_frame_roles_drive_mode(idea):
    idea["target_model"] = "seedance-2.0"
    idea["assets"] = [make_asset("a", "first_frame"), make_asset("b", "last_frame")]
    plan = await engine().create_plan(IdeaRequest.model_validate(idea))
    shots = plan.treatment.all_shots
    # With one shot carrying both frames the mode is first+last; with several shots, frames sit on shot 1 / last.
    assert {b.usage.value for b in shots[0].bindings} >= {"first_frame"}
    assert {b.usage.value for b in shots[-1].bindings} >= {"last_frame"}


async def test_recompile_retargets_without_llm(idea_model):
    e = engine()
    plan = await e.create_plan(idea_model)
    again = await e.recompile(plan, "seedance-2.0")
    assert again.id != plan.id and again.meta.recompiled_from == plan.id
    assert again.params.target_model == "seedance-2.0"
    assert {p.model_id for p in again.prompts} == {"seedance-2.0"}
    assert again.treatment == plan.treatment


async def test_unsupported_resolution_falls_back_with_warning(idea):
    idea["resolution"] = "4k"  # not available on 2.5
    plan = await engine().create_plan(IdeaRequest.model_validate(idea))
    assert plan.params.resolution == "720p"
    assert any("4k" in w for w in plan.warnings)


async def test_unused_product_asset_is_reported(idea):
    # the fake planner places at most 3 images per shot, so the 4th product is never used
    idea["assets"] = [make_asset(f"p{i}", "product") for i in range(4)]
    plan = await engine().create_plan(IdeaRequest.model_validate(idea))
    assert any("'p3'" in w and "not used" in w for w in plan.warnings)
