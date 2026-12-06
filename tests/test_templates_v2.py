from director.core.config import Settings
from director.domain.models import CreativeBriefV2, PlanMetaV2, PromptPlan, TreatmentV2
from director.engine.engine import PromptEngine
from director.llm.fake import FakeLLMClient
from director.models.registry import build_default_registry
from director.prompts.templates import PromptTemplates


class RecordingLLM(FakeLLMClient):
    def __init__(self):
        self.requests = []

    async def complete_json(self, request):
        self.requests.append(request)
        return await super().complete_json(request)


def engine(llm, version):
    return PromptEngine(
        llm=llm,
        templates=PromptTemplates(version),
        registry=build_default_registry(),
        settings=Settings(_env_file=None, env="test", prompt_version=version),
    )


async def test_v2_context_and_stored_ir(idea_model):
    llm = RecordingLLM()
    e = engine(llm, "v2")
    plan = await e.create_plan(idea_model.model_copy(update={"target_model": "seedance-2.0"}))
    assert len(llm.requests) == 2
    assert idea_model.idea in llm.requests[1].user
    assert "product_commercial" in llm.requests[1].user
    assert "Current compiler maps ordered reference images" in llm.requests[1].user
    assert "files.articog.in" not in llm.requests[1].user
    assert isinstance(plan.brief, CreativeBriefV2)
    assert isinstance(plan.treatment, TreatmentV2)
    assert isinstance(plan.meta, PlanMetaV2)
    assert plan.treatment.all_shots[0].temporal_direction is not None
    restored = PromptPlan.model_validate_json(plan.model_dump_json())
    assert restored == plan
    child = await e.recompile(plan, "seedance-2.0")
    assert len(llm.requests) == 2
    assert child.treatment == plan.treatment
    assert child.meta.planning_model_id == "seedance-2.0"


async def test_v1_serialization_remains_legacy(idea_model):
    plan = await engine(RecordingLLM(), "v1").create_plan(idea_model)
    data = plan.model_dump()
    assert "content_type" not in data["brief"]
    assert "temporal_direction" not in data["treatment"]["scenes"][0]["shots"][0]
    assert "model_profile_version" not in data["meta"]


async def test_v2_audio_disabled(idea_model):
    llm = RecordingLLM()
    request = idea_model.model_copy(update={"generate_audio": False, "target_model": "seedance-2.0"})
    plan = await engine(llm, "v2").create_plan(request)
    assert all(s.audio is None and s.voiceover is None for s in plan.treatment.all_shots)
    assert all(not p.gateway_payload["generate_audio"] for p in plan.prompts)
