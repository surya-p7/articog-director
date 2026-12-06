from copy import deepcopy

import pytest

from director.domain.models import IdeaRequest
from director.evaluation.benchmark import ARMS, generation_manifest
from director.evaluation.blind_review import build_review
from director.evaluation.dataset import BenchmarkCase
from director.evaluation.human import VideoOutcomes
from director.evaluation.score import score_prompt_review, score_video_outcomes
from director.intelligence.context_builder import request_context

DIGEST = "a" * 64


@pytest.fixture
def experiment():
    cases = [BenchmarkCase(id=f"case-{i}", category="product", request=IdeaRequest(idea="A ceramic cup"))
             for i in range(2)]
    rows = []
    for case in cases:
        for arm in ARMS:
            job = {
                "model_id": "seedance-2.0", "endpoint": "seedance-v2.0-t2v", "mode": "text_to_video",
                "duration_seconds": 5, "prompt": f"sample {arm}",
                "gateway_payload": {"prompt": f"sample {arm}", "duration": 5},
            }
            rows.append({"case_id": case.id, "arm": arm, "status": "success", "prompts": [job]})
    report = {"mode": "live_llm", "schema_version": 1, "dataset_sha256": DIGEST,
              "cases": len(cases), "rows": rows, "generation_manifest": generation_manifest(rows)}
    tasks, key = build_review(report, 2026)
    for task, case in zip(tasks, cases, strict=True):
        task["original_request"] = request_context(case.request)
        task["review"] = {"preferred_id": next(c["id"] for c in task["candidates"] if key[c["id"]] == "v2"),
                          "tie": False, "reason": "More concrete direction."}
    return report, cases, tasks, key


def test_blind_review_scores_complete_cohort(experiment):
    report, cases, tasks, key = experiment
    tasks[1]["review"] = {"preferred_id": None, "tie": True, "reason": "Equivalent direction."}
    result = score_prompt_review(report, cases, DIGEST, tasks, key, seed=2026)
    assert result["counts"] == {"v1": 0, "v2": 1, "tie": 1}
    assert result["v2_preference_among_decisive"] == 1
    assert result["ties_fraction"] == 0.5
    assert result["v2_decisive_wilson_95_interval"][0] < 1


def test_all_ties_not_reported_as_decisive_win(experiment):
    report, cases, tasks, key = experiment
    for task in tasks:
        task["review"] = {"preferred_id": None, "tie": True, "reason": "Equivalent."}
    result = score_prompt_review(report, cases, DIGEST, tasks, key, seed=2026)
    assert result["v2_preference_among_decisive"] is None
    assert result["v2_decisive_wilson_95_interval"] is None


@pytest.mark.parametrize("change", ["missing", "duplicate", "edited", "foreign_choice", "both", "unanswered", "key"])
def test_invalid_review_rejected(experiment, change):
    report, cases, tasks, key = experiment
    if change == "missing":
        tasks.pop()
    elif change == "duplicate":
        tasks.append(deepcopy(tasks[0]))
    elif change == "edited":
        tasks[0]["candidates"][0]["prompt"] += " changed"
    elif change == "foreign_choice":
        tasks[0]["review"]["preferred_id"] = tasks[1]["candidates"][0]["id"]
    elif change == "both":
        tasks[0]["review"]["tie"] = True
    elif change == "unanswered":
        tasks[0]["review"]["preferred_id"] = None
    else:
        key = {k: "v1" for k in key}
    with pytest.raises(ValueError):
        score_prompt_review(report, cases, DIGEST, tasks, key, seed=2026)


@pytest.mark.parametrize("change", ["fake", "digest", "manifest", "rows"])
def test_invalid_experiment_rejected(experiment, change):
    report, cases, tasks, key = experiment
    if change == "fake":
        report["mode"] = "offline_fake"
    elif change == "digest":
        report["dataset_sha256"] = "wrong"
    elif change == "manifest":
        report["generation_manifest"] = report["generation_manifest"][:1]
    else:
        report["rows"].append(report["rows"][0])
    with pytest.raises(ValueError):
        score_prompt_review(report, cases, DIGEST, tasks, key, seed=2026)


def outcome_rows(cases):
    return [
        {"case_id": case.id, "arm": arm, "attempt": 1, "accepted": arm == "v2",
         "intent": 4, "visual_quality": 4, "continuity": 4, "cost_usd": 1.5, "reviewer_id": "r1"}
        for case in cases for arm in ARMS
    ]


def test_video_outcomes_paired_comparison_and_cost(experiment):
    report, cases, _, _ = experiment
    rows = outcome_rows(cases)
    raw = next(row for row in rows if row["arm"] == "raw")
    rows.append(raw | {"attempt": 2, "accepted": True})
    result = score_video_outcomes(report, cases, DIGEST, VideoOutcomes(outcomes=rows))
    assert result["arms"]["v2"]["first_attempt_acceptance"] == 1
    assert result["arms"]["raw"]["generation_cost_per_accepted_case_usd"] == 4.5
    assert result["paired_v2_first_attempt"]["raw"]["v2_only"] == 2
    assert result["paired_v2_first_attempt"]["raw"]["first_attempt_acceptance_difference"] == 1


@pytest.mark.parametrize("change", ["missing", "foreign", "after_accept"])
def test_video_outcomes_require_complete_matched_cohort(experiment, change):
    report, cases, _, _ = experiment
    rows = outcome_rows(cases)
    if change == "missing":
        rows.pop()
    elif change == "foreign":
        rows.append(rows[0] | {"case_id": "outside"})
    else:
        rows.append(rows[-1] | {"attempt": 2})
    with pytest.raises(ValueError):
        score_video_outcomes(report, cases, DIGEST, VideoOutcomes(outcomes=rows))
