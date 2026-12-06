import pytest

from director.core.config import Settings
from director.core.errors import LLMOutputInvalid, PlanInvalid
from director.engine.engine import PromptEngine
from director.llm.fake import FakeLLMClient
from director.models.registry import build_default_registry
from director.prompts.templates import PromptTemplates


class TooManyShots(FakeLLMClient):
    async def complete_json(self, request):
        result = await super().complete_json(request)
        if request.stage == "plan":
            shot = result["scenes"][0]["shots"][0]
            result["scenes"][0]["shots"] = [dict(shot, duration_seconds=4) for _ in range(5)]
            result["scenes"] = result["scenes"][:1]
        return result


def engine(client, **kwargs):
    settings = Settings(_env_file=None, env="test", **kwargs)
    return PromptEngine(
        llm=client,
        templates=PromptTemplates("v1"),
        registry=build_default_registry(),
        settings=settings,
    )


async def test_planner_rejects_excess_shots_even_when_runtime_fits(idea_model):
    with pytest.raises(LLMOutputInvalid):
        await engine(TooManyShots(), max_shots=3, llm_max_attempts=2).create_plan(idea_model)


async def test_infeasible_shot_limit_is_reported(idea_model):
    with pytest.raises(PlanInvalid, match="shot limits"):
        await engine(FakeLLMClient(), max_shots=1).create_plan(idea_model)
