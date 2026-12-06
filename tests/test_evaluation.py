from argparse import Namespace
from pathlib import Path

import pytest

from director.core.config import Settings
from director.evaluation.benchmark import ARMS, execute, generation_manifest, run_case
from director.evaluation.dataset import load_cases
from director.evaluation.human import VideoOutcomes
from director.llm.fake import FakeLLMClient
from director.models.registry import build_default_registry

DATASET = Path(__file__).parents[1] / "evaluation/datasets/baseline.jsonl"


def test_dataset_has_100_unique_cases():
    cases, digest = load_cases(DATASET)
    assert len(cases) == 100
    assert len(digest) == 64
    assert {case.category for case in cases} == {
        "product", "cinematic", "ugc", "continuity", "fashion", "conditioning", "edge"
    }


async def test_offline_benchmark_full_dataset_never_exports_live_jobs():
    report = await execute(Namespace(dataset=DATASET, limit=None, revision="test", allow_live_llm=False,
                                     quality_review="off"))
    assert report["mode"] == "offline_fake"
    assert report["cases"] == 100
    assert len(report["rows"]) == 400
    assert not report["generation_manifest"]
    assert report["video_generation_performed"] is False
    assert report["summary"]["v2"]["attempted"] == 100
    assert report["summary"]["v2"]["expectations_met"] >= 95
    assert report["summary"]["raw"]["logical_calls"] == 0


async def test_required_asset_rejection_counted_not_quality_success():
    cases, _ = load_cases(DATASET)
    case = next(c for c in cases if c.id == "edge-05")
    row = await run_case(case, "v2", FakeLLMClient(), build_default_registry(), Settings(_env_file=None))
    assert row["status"] == "rejected"
    assert row["expectation_met"] is True


async def test_manifest_only_equal_execution_settings():
    cases, _ = load_cases(DATASET)
    case = next(c for c in cases if c.id == "product-02")
    rows = [await run_case(case, arm, FakeLLMClient(), build_default_registry(), Settings(_env_file=None))
            for arm in ARMS]
    manifest = generation_manifest(rows)
    assert len(manifest) == 1
    rows[-1]["prompts"][0]["gateway_payload"]["resolution"] = "1080p"
    assert not generation_manifest(rows)


def test_cost_per_accepted_includes_failed_attempts():
    common = {"arm": "v2", "case_id": "a", "intent": 4, "visual_quality": 4,
              "continuity": 4, "reviewer_id": "reviewer-1", "cost_usd": 1.5}
    result = VideoOutcomes.model_validate({"outcomes": [
        common | {"attempt": 1, "accepted": False},
        common | {"attempt": 2, "accepted": True},
    ]}).summary()["v2"]
    assert result["first_attempt_acceptance"] == 0
    assert result["generation_cost_per_accepted_case_usd"] == 3


def test_duplicate_video_attempts_rejected():
    row = {"arm": "v2", "case_id": "a", "attempt": 1, "accepted": True, "intent": 4,
           "visual_quality": 4, "continuity": 4, "reviewer_id": "r", "cost_usd": 1}
    with pytest.raises(ValueError, match="adjudicated"):
        VideoOutcomes.model_validate({"outcomes": [row, row]})
