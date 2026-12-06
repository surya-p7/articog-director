from director.domain.creative import ContentType
from director.intelligence.context_builder import planning_context, request_context
from director.models.registry import build_default_registry


def test_context_selects_one_playbook_and_matching_profile():
    registry = build_default_registry()
    spec = registry.get("seedance-2.0")
    profile = registry.profile_for(spec.id, "1.0.0")
    data = planning_context(spec, profile, ContentType.FASHION)
    assert data["creative_playbook"]["id"] == "fashion"
    assert data["prompt_profile"]["model_id"] == spec.id
    assert "reference_to_video" in data["capabilities"]["registered_modes"]


def test_request_context_excludes_asset_urls(idea_model):
    data = request_context(idea_model)
    assert data["idea"] == idea_model.idea
    assert data["assets"][0]["id"] == idea_model.assets[0].id
    assert "url" not in data["assets"][0]
