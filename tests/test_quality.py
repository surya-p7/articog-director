import asyncio

import pytest

from director.core.config import Settings
from director.core.errors import PlanBudgetExceeded, PlanDeadlineExceeded, PlanInvalid
from director.engine.engine import PromptEngine
from director.llm.fake import FakeLLMClient
from director.models.registry import build_default_registry
from director.prompts.templates import PromptTemplates

ISSUE = {"shot_index": 1, "category": "camera", "repair_instruction": "Use a static camera."}


class ScriptedQuality(FakeLLMClient):
    def __init__(self, reviews=(), patch=None):
        self.reviews = iter(reviews)
        self.patch = patch or {"shot_index": 1, "camera": "static"}
        self.stages = []

    async def complete_json(self, request):
        self.stages.append(request.stage)
        if request.stage == "critique":
            return {"issues": next(self.reviews)}
        if request.stage == "repair":
            return {"patches": [self.patch]}
        return await super().complete_json(request)


def engine(llm, **kwargs):
    return PromptEngine(
        llm=llm, templates=PromptTemplates("v2"), registry=build_default_registry(),
        settings=Settings(_env_file=None, env="test", prompt_version="v2", **kwargs),
    )


def compatible(idea_model):
    return idea_model.model_copy(update={"target_model": "seedance-2.0"})


async def test_off_keeps_two_calls(idea_model):
    llm = ScriptedQuality()
    plan = await engine(llm).create_plan(compatible(idea_model))
    assert llm.stages == ["understand", "plan"]
    assert plan.meta.quality.status == "skipped"
    assert plan.meta.llm_execution.logical_calls == 2
    assert plan.meta.llm_execution.requested_output_tokens == 8000


async def test_auto_reviews_asset_request(idea_model):
    llm = ScriptedQuality([[]])
    plan = await engine(llm, quality_review="auto").create_plan(compatible(idea_model))
    assert plan.meta.quality.status == "accepted"
    assert llm.stages == ["understand", "plan", "critique"]


async def test_auto_skips_simple_request(idea_model):
    llm = ScriptedQuality()
    req = compatible(idea_model).model_copy(update={"assets": [], "duration_seconds": 4})
    plan = await engine(llm, quality_review="auto").create_plan(req)
    assert plan.meta.quality.status == "skipped"


async def test_repair_preserves_timeline_assets_and_other_shots(idea_model):
    req = compatible(idea_model)
    baseline = await engine(ScriptedQuality()).create_plan(req)
    llm = ScriptedQuality([[ISSUE], []])
    e = engine(llm, quality_review="always")
    plan = await e.create_plan(req)
    assert llm.stages == ["understand", "plan", "critique", "repair", "critique"]
    assert plan.meta.quality.status == "repaired"
    assert plan.meta.quality.repaired_shots == [1]
    assert plan.treatment.all_shots[0].camera == "static"
    assert plan.treatment.all_shots[0].bindings == baseline.treatment.all_shots[0].bindings
    assert plan.treatment.all_shots[0].duration_seconds == baseline.treatment.all_shots[0].duration_seconds
    assert plan.treatment.all_shots[1:] == baseline.treatment.all_shots[1:]
    assert "Camera: static" in plan.prompts[0].prompt
    child = await e.recompile(plan, "seedance-2.0")
    assert child.meta.quality.status == "not_reassessed"
    assert child.meta.llm_execution.logical_calls == 0
    assert len(llm.stages) == 5


async def test_unresolved_defect_stops_after_one_repair(idea_model):
    llm = ScriptedQuality([[ISSUE], [ISSUE]])
    with pytest.raises(PlanInvalid, match="one targeted repair"):
        await engine(llm, quality_review="always").create_plan(compatible(idea_model))
    assert llm.stages.count("repair") == 1


async def test_budget_stops_before_extra_provider_call(idea_model):
    llm = ScriptedQuality()
    with pytest.raises(PlanBudgetExceeded):
        await engine(llm, quality_review="always", plan_max_llm_calls=2).create_plan(compatible(idea_model))
    assert llm.stages == ["understand", "plan"]


async def test_output_allowance_stops_before_extra_provider_call(idea_model):
    llm = ScriptedQuality()
    with pytest.raises(PlanBudgetExceeded):
        await engine(llm, quality_review="always", plan_max_output_tokens=8000).create_plan(compatible(idea_model))
    assert llm.stages == ["understand", "plan"]


class SlowLLM(FakeLLMClient):
    async def complete_json(self, request):
        await asyncio.sleep(1)
        return await super().complete_json(request)


async def test_deadline_cancels_provider(idea_model):
    with pytest.raises(PlanDeadlineExceeded):
        await engine(SlowLLM(), plan_timeout_s=0.01).create_plan(compatible(idea_model))
