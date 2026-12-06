"""Export matched live prompt pairs with opaque IDs and a separate answer key.

This is a prompt-only review, not a video-quality score.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

from director.evaluation.dataset import load_cases
from director.intelligence.context_builder import request_context


def build_review(report: dict[str, Any], seed: int) -> tuple[list[dict[str, Any]], dict[str, str]]:
    if report.get("mode") != "live_llm":
        raise ValueError("Blind creative review requires a live LLM report")
    rng = random.Random(seed)
    tasks = []
    key = {}
    for group in report["generation_manifest"]:
        arms = ["v1", "v2"]
        rng.shuffle(arms)
        candidates = []
        for arm in arms:
            token = f"{rng.getrandbits(128):032x}"
            job = group["jobs"][arm]
            candidates.append({"id": token, "prompt": job["prompt"]})
            key[token] = arm
        job = group["jobs"]["v1"]
        tasks.append({
            "case_id": group["case_id"],
            "model_id": job["model_id"],
            "duration_seconds": job["duration_seconds"],
            "candidates": candidates,
            "review": {"preferred_id": None, "tie": False, "reason": ""},
        })
    return tasks, key


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--dataset", type=Path, default=Path("evaluation/datasets/baseline.jsonl"))
    parser.add_argument("--review", required=True, type=Path)
    parser.add_argument("--key", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    cases, digest = load_cases(args.dataset)
    if report.get("dataset_sha256") != digest:
        parser.error("Dataset hash differs from the benchmark report")
    tasks, key = build_review(report, args.seed)
    if not tasks:
        parser.error("No comparable live prompt pairs available")
    by_id = {c.id: c for c in cases}
    for task in tasks:
        task["original_request"] = request_context(by_id[task["case_id"]].request)
    if args.review.resolve() == args.key.resolve() or args.review.exists() or args.key.exists():
        parser.error("Review and answer key must be distinct new files")
    for path, data in ((args.review, tasks), (args.key, key)):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as out:
            json.dump(data, out, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
