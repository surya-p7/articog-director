from argparse import Namespace
from pathlib import Path

import pytest

from director.core.config import Settings
from director.evaluation.benchmark import (
    execute,
    live_preflight,
    preview,
    select_cases,
)
from director.evaluation.dataset import load_cases
from director.models.registry import build_default_registry

DATASET = Path(__file__).parents[1] / "evaluation/datasets/baseline.jsonl"


def test_matched_filter_precedes_limit_and_preserves_order():
    cases, _ = load_cases(DATASET)
    registry = build_default_registry()
    selected = select_cases(cases, registry, Settings(_env_file=None), matched_only=True, limit=3)
    assert [case.id for case in selected] == ["product-01", "product-02", "product-03"]
    assert all(not case.request.assets for case in selected)
    selected = select_cases(cases, registry, Settings(_env_file=None), matched_only=True,
                            case_ids=["product-03", "product-02"])
    assert [case.id for case in selected] == ["product-03", "product-02"]


@pytest.mark.parametrize("ids,limit", [
    (["unknown"], None),
    (["product-02", "product-02"], None),
    (["product-02"], 1),
    (None, 0),
])
def test_bad_selection_rejected(ids, limit):
    cases, _ = load_cases(DATASET)
    with pytest.raises(ValueError):
        select_cases(cases, build_default_registry(), Settings(_env_file=None), case_ids=ids, limit=limit)


def test_matched_only_rejects_explicit_ineligible_case():
    cases, _ = load_cases(DATASET)
    asset_case = next(case for case in cases if case.request.assets)
    with pytest.raises(ValueError, match="eligibility"):
        select_cases(cases, build_default_registry(), Settings(_env_file=None),
                     matched_only=True, case_ids=[asset_case.id])
    config = Settings(_env_file=None, max_duration_seconds=6, default_duration_seconds=6)
    with pytest.raises(ValueError, match="eligibility"):
        select_cases(cases, build_default_registry(), config, matched_only=True, case_ids=["product-01"])


def test_preflight_does_not_create_provider(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Preflight must not build an LLM client")

    cfg = Settings(_env_file=None, llm_provider="openai", llm_model="test-model")
    monkeypatch.setattr("director.evaluation.benchmark.Settings", lambda: cfg)
    monkeypatch.setattr("director.evaluation.benchmark.build_llm", forbidden)
    args = Namespace(dataset=DATASET, limit=None, case_id=["product-02", "product-03"],
                     matched_only=True, revision="test", allow_live_llm=False,
                     preflight_only=True, quality_review="off")
    report = preview(args)
    assert report["mode"] == "preflight_only"
    assert report["selection"]["case_ids"] == args.case_id
    assert report["required_caps"] == {
        "worst_case_logical_calls": 50, "worst_case_requested_output_tokens": 196000,
    }
    assert not report["provider_client_created"]


def test_live_caps_support_explicit_ids():
    args = Namespace(limit=None, case_id=["product-02"], max_live_calls=25, max_live_output_tokens=98000)
    assert live_preflight(args, Settings(_env_file=None), 1)["worst_case_logical_calls"] == 25


async def test_selected_offline_report_remains_offline():
    args = Namespace(dataset=DATASET, limit=None, case_id=["product-02"], matched_only=True,
                     revision="test", allow_live_llm=False, quality_review="off")
    report = await execute(args)
    assert report["selection"]["case_ids"] == ["product-02"]
    assert report["cases"] == 1
    assert len(report["rows"]) == 4
    assert not report["generation_manifest"]
    assert report["mode"] == "offline_fake"
