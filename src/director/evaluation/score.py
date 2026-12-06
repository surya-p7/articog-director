"""Score recorded matched experiments offline; never call an LLM or Gateway."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from pydantic import Field, StrictBool, model_validator

from director.domain.models import StrictBase
from director.evaluation.benchmark import ARMS, generation_manifest
from director.evaluation.blind_review import build_review
from director.evaluation.dataset import BenchmarkCase, load_cases
from director.evaluation.human import VideoOutcomes
from director.intelligence.context_builder import request_context


class PromptDecision(StrictBase):
    preferred_id: str | None = None
    tie: StrictBool = False
    reason: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def _exclusive(self) -> PromptDecision:
        if self.tie == (self.preferred_id is not None):
            raise ValueError("Select exactly one candidate or a tie")
        return self


def matched_cases(report: dict[str, Any], cases: list[BenchmarkCase], digest: str) -> dict[str, BenchmarkCase]:
    """Reject stale or edited manifests and reports not based on the supplied dataset."""
    if report.get("mode") != "live_llm" or report.get("schema_version") != 1:
        raise ValueError("Scoring requires a supported live LLM report")
    if report.get("dataset_sha256") != digest:
        raise ValueError("Dataset hash differs from the benchmark report")
    rows = report["rows"]
    keys = [(r["case_id"], r["arm"]) for r in rows]
    by_id = {case.id: case for case in cases}
    row_ids = {case_id for case_id, _ in keys}
    if (len(keys) != len(set(keys)) or not row_ids <= by_id.keys()
            or len(row_ids) != report["cases"]
            or set(keys) != {(case_id, arm) for case_id in row_ids for arm in ARMS}):
        raise ValueError("Benchmark rows do not form a complete four-arm cohort")
    manifest = generation_manifest(rows)
    if not manifest or manifest != report["generation_manifest"]:
        raise ValueError("Missing or inconsistent matched generation manifest")
    return {group["case_id"]: by_id[group["case_id"]] for group in manifest}


def _wilson(wins: int, n: int) -> list[float] | None:
    if not n:
        return None
    p, z = wins / n, 1.959963984540054
    denominator = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denominator
    radius = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return [max(0.0, center - radius), min(1.0, center + radius)]


def score_prompt_review(
    report: dict[str, Any], cases: list[BenchmarkCase], digest: str,
    review: list[dict[str, Any]], key: dict[str, str], *, seed: int,
) -> dict[str, Any]:
    by_id = matched_cases(report, cases, digest)
    tasks, expected_key = build_review(report, seed)
    if key != expected_key:
        raise ValueError("Answer key does not match this report and review seed")
    expected = {}
    for task in tasks:
        task["original_request"] = request_context(by_id[task["case_id"]].request)
        expected[task["case_id"]] = {k: v for k, v in task.items() if k != "review"}
    seen: set[str] = set()
    counts = {"v1": 0, "v2": 0, "tie": 0}
    by_category: dict[str, dict[str, int]] = {}
    for task in review:
        case_id = task["case_id"]
        if case_id in seen or case_id not in expected:
            raise ValueError("Duplicate or unknown reviewed case")
        if {k: v for k, v in task.items() if k != "review"} != expected[case_id]:
            raise ValueError("Review task differs from its original export")
        decision = PromptDecision.model_validate(task["review"])
        candidate_ids = {c["id"] for c in task["candidates"]}
        if decision.preferred_id is not None and decision.preferred_id not in candidate_ids:
            raise ValueError("Preferred candidate is not in this pair")
        winner = "tie" if decision.tie else key[decision.preferred_id]
        counts[winner] += 1
        category = by_id[case_id].category
        bucket = by_category.setdefault(category, {"v1": 0, "v2": 0, "tie": 0})
        bucket[winner] += 1
        seen.add(case_id)
    if seen != expected.keys():
        raise ValueError("Every matched case requires one completed adjudicated decision")
    decisive = counts["v1"] + counts["v2"]
    return {
        "kind": "prompt_preference", "matched_cases": len(seen),
        "benchmark_cases": report["cases"], "counts": counts, "by_category": by_category,
        "v2_preference_among_decisive": counts["v2"] / decisive if decisive else None,
        "v2_decisive_wilson_95_interval": _wilson(counts["v2"], decisive),
        "ties_fraction": counts["tie"] / len(seen),
        "limitations": [
            "Descriptive single-adjudication prompt preference, not video quality.",
            "The interval assumes independent cases and excludes ties; this is a selected development cohort.",
        ],
    }


def score_video_outcomes(
    report: dict[str, Any], cases: list[BenchmarkCase], digest: str, outcomes: VideoOutcomes,
) -> dict[str, Any]:
    by_id = matched_cases(report, cases, digest)
    groups: dict[tuple[str, str], list] = {}
    for row in outcomes.outcomes:
        if row.case_id not in by_id:
            raise ValueError("Outcome is outside the matched generation manifest")
        groups.setdefault((row.case_id, row.arm), []).append(row)
    if groups.keys() != {(case_id, arm) for case_id in by_id for arm in ARMS}:
        raise ValueError("Every matched case requires outcomes for all four arms")
    for items in groups.values():
        items.sort(key=lambda row: row.attempt)
        if any(row.accepted for row in items[:-1]):
            raise ValueError("Attempts must stop after first acceptance")
    paired = {}
    for other in ("raw", "generic", "v1"):
        cells = {"both_accepted": 0, "v2_only": 0, "other_only": 0, "neither": 0}
        for case_id in by_id:
            a = groups[(case_id, "v2")][0].accepted
            b = groups[(case_id, other)][0].accepted
            cell = "both_accepted" if a and b else "v2_only" if a else "other_only" if b else "neither"
            cells[cell] += 1
        paired[other] = cells | {
            "first_attempt_acceptance_difference": (cells["v2_only"] - cells["other_only"]) / len(by_id)
        }
    return {
        "kind": "recorded_video_outcomes", "matched_cases": len(by_id),
        "benchmark_cases": report["cases"], "arms": outcomes.summary(), "paired_v2_first_attempt": paired,
        "limitations": [
            "Manually supplied adjudications and costs, not verified provider invoices or video files.",
            "Matching uses the report manifest; actual execution settings and reviewer blinding require operator evidence.",
            "Costs exclude prompt-generation fees unless the experimenter includes them consistently.",
            "No causal or generalization claim; only this selected matched development cohort is summarized.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--dataset", type=Path, default=Path("evaluation/datasets/baseline.jsonl"))
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--review", type=Path)
    inputs.add_argument("--outcomes", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.review) != bool(args.key):
        parser.error("--review and --key must be supplied together")
    raw = args.report.read_bytes()
    report = json.loads(raw)
    cases, digest = load_cases(args.dataset)
    if args.review:
        review = json.loads(args.review.read_text())
        key = json.loads(args.key.read_text())
        result = score_prompt_review(report, cases, digest, review, key, seed=args.seed)
    else:
        result = score_video_outcomes(report, cases, digest, VideoOutcomes.model_validate_json(args.outcomes.read_bytes()))
    result.update(
        schema_version=1, report_sha256=hashlib.sha256(raw).hexdigest(), dataset_sha256=digest,
        benchmark_revision=report["revision"], provider=report["provider"], llm_model=report["llm_model"],
        quality_review=report["quality_review"],
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2, allow_nan=False)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
