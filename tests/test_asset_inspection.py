from io import BytesIO

import pytest
from PIL import Image

from director.core.config import Settings
from director.core.errors import LLMOutputInvalid, PlanInvalid
from director.engine.engine import PromptEngine
from director.intelligence.asset_images import ResolvedImage, normalize_image
from director.llm.fake import FakeLLMClient
from director.models.registry import build_default_registry
from director.prompts.templates import PromptTemplates


def png():
    output = BytesIO()
    Image.new("RGB", (1200, 500), "red").save(output, format="PNG")
    return output.getvalue()


def test_normalize_bounds_and_reencodes():
    image = normalize_image("a", png())
    assert image.media_type == "image/png"
    with Image.open(BytesIO(image.data)) as decoded:
        assert max(decoded.size) == 1024
        assert not decoded.info


@pytest.mark.parametrize("data", [b"", b"not an image", b"x" * (5 * 1024 * 1024 + 1)])
def test_invalid_image_is_rejected(data):
    with pytest.raises(PlanInvalid):
        normalize_image("a", data)


class Resolver:
    def __init__(self, asset, mismatch=False):
        self.asset = asset
        self.mismatch = mismatch
        self.calls = []

    async def resolve_image(self, tenant_id, asset_id, *, max_bytes):
        self.calls.append((tenant_id, asset_id, max_bytes))
        return ResolvedImage("other" if self.mismatch else tenant_id, asset_id, str(self.asset.url), png())


class VisionFixture(FakeLLMClient):
    def __init__(self, wrong=False):
        self.requests = []
        self.wrong = wrong

    async def complete_json(self, request):
        self.requests.append(request)
        if request.stage == "inspect_assets":
            return {"observations": [
                {"asset_id": "unknown" if self.wrong else image.asset_id, "visible_subject": "red rectangle"}
                for image in request.images
            ]}
        return await super().complete_json(request)


def engine(llm, resolver=None, enabled=True):
    return PromptEngine(
        llm=llm, templates=PromptTemplates("v2"), registry=build_default_registry(),
        settings=Settings(_env_file=None, env="test", prompt_version="v2", asset_inspection=enabled),
        asset_resolver=resolver,
    )


def test_enabled_requires_resolver():
    with pytest.raises(ValueError, match="trusted asset resolver"):
        engine(VisionFixture())


async def test_disabled_never_resolves_assets(idea_model):
    req = idea_model.model_copy(update={"target_model": "seedance-2.0"})
    resolver = Resolver(req.assets[0])
    llm = VisionFixture()
    plan = await engine(llm, resolver, enabled=False).create_plan(req, tenant_id="tenant")
    assert not resolver.calls
    assert len(llm.requests) == 2
    assert not plan.meta.asset_observations


async def test_authorized_image_observations_reach_planner(idea_model):
    req = idea_model.model_copy(update={"target_model": "seedance-2.0", "assets": idea_model.assets[:1]})
    resolver = Resolver(req.assets[0])
    llm = VisionFixture()
    plan = await engine(llm, resolver).create_plan(req, tenant_id="tenant")
    assert [r.stage for r in llm.requests] == ["inspect_assets", "understand", "plan"]
    assert resolver.calls[0][:2] == ("tenant", req.assets[0].id)
    assert llm.requests[0].images
    assert not llm.requests[1].images and not llm.requests[2].images
    assert "red rectangle" in llm.requests[1].user and "red rectangle" in llm.requests[2].user
    assert str(req.assets[0].url) not in llm.requests[0].user
    assert plan.meta.asset_observations[0].visible_subject == "red rectangle"
    assert plan.meta.llm_execution.logical_calls == 3


async def test_tenant_mismatch_blocks_before_llm(idea_model):
    req = idea_model.model_copy(update={"target_model": "seedance-2.0", "assets": idea_model.assets[:1]})
    llm = VisionFixture()
    with pytest.raises(PlanInvalid, match="authorized request"):
        await engine(llm, Resolver(req.assets[0], mismatch=True)).create_plan(req, tenant_id="tenant")
    assert not llm.requests


async def test_unknown_observation_id_rejected(idea_model):
    req = idea_model.model_copy(update={"target_model": "seedance-2.0", "assets": idea_model.assets[:1]})
    with pytest.raises(LLMOutputInvalid):
        await engine(VisionFixture(wrong=True), Resolver(req.assets[0])).create_plan(req, tenant_id="tenant")
