"""Bounded in-process fake-provider load smoke; no external API or database."""
from __future__ import annotations

import argparse
import asyncio
import json
import math
from collections import Counter
from time import perf_counter

import httpx

from director.app import create_app
from director.core.config import Settings


async def run(count: int, concurrency: int) -> dict:
    if not 1 <= count <= 1000 or not 1 <= concurrency <= min(count, 64):
        raise ValueError("Use 1–1000 requests and 1–64 concurrent requests")
    cfg = Settings(_env_file=None, env="test", llm_provider="fake", storage_backend="memory",
                   api_keys="", prompt_version="v2", quality_review="off", asset_inspection=False,
                   admission_enabled=False, metrics_enabled=False, cors_origins="")
    app = create_app(cfg)
    gate = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://offline") as client:
        async def request():
            async with gate:
                start = perf_counter()
                response = await client.post("/v1/plans", json={
                    "idea": "A stationary ceramic cup in soft window light.",
                    "target_model": "seedance-2.0", "duration_seconds": 6,
                })
                return response.status_code, (perf_counter() - start) * 1000

        start = perf_counter()
        results = await asyncio.gather(*(request() for _ in range(count)))
        elapsed = perf_counter() - start
    times = sorted(t for _, t in results)
    return {"mode": "offline_fake", "requests": count, "concurrency": concurrency,
            "statuses": dict(Counter(status for status, _ in results)),
            "elapsed_seconds": round(elapsed, 3),
            "p95_ms": round(times[math.ceil(0.95 * count) - 1], 3),
            "requests_per_second": round(count / max(elapsed, 1e-9), 2)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=50)
    parser.add_argument("--concurrency", type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.requests, args.concurrency)), indent=2))


if __name__ == "__main__":
    main()
