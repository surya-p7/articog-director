"""Offline job lifecycle rehearsal. Only synthetic receipts and artifacts, no network.

This deliberately does not read or update director.generation_jobs.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from typing import Literal

from director.container import build_container
from director.core.config import Settings
from director.core.errors import GatewayError, GatewayOutcomeUnknown
from director.domain.execution import Attempt, AttemptStatus
from director.domain.models import IdeaRequest

Scenario = Literal["success", "lost_receipt", "interrupted", "poll_error", "provider_failed"]
SCENARIOS = ("success", "lost_receipt", "interrupted", "poll_error", "provider_failed")
TENANT = "offline_rehearsal"


class Journal:
    """A compare-and-swap model for a future durable journal. Process-local only."""

    def __init__(self, job_ids: list[str]) -> None:
        self._records = {job_id: Attempt(job_id) for job_id in job_ids}

    def get(self, job_id: str) -> Attempt:
        return self._records[job_id]

    def cas(self, previous: Attempt, updated: Attempt) -> bool:
        if (updated.job_id != previous.job_id
                or updated.revision != previous.revision + 1
                or self.get(previous.job_id) != previous):
            return False
        self._records[previous.job_id] = updated
        return True


class SimulatedGateway:
    """Local scripted simulator; does not implement or imply an actual Gateway contract."""

    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.submissions: Counter[str] = Counter()
        self.polls: Counter[str] = Counter()

    async def submit(self, job_id: str) -> str:
        self.submissions[job_id] += 1
        # Yield to let concurrent workers contend for the same simulated claim.
        await asyncio.sleep(0)
        if self.scenario == "lost_receipt":
            raise GatewayOutcomeUnknown("Simulated lost receipt")
        return "simulated_receipt_" + job_id

    async def poll(self, job_id: str, remote_id: str) -> tuple[AttemptStatus, str | None]:
        if remote_id != "simulated_receipt_" + job_id:
            raise GatewayError("Simulated receipt mismatch")
        self.polls[job_id] += 1
        await asyncio.sleep(0)
        if self.scenario == "poll_error" and self.polls[job_id] == 1:
            raise GatewayError("Simulated polling failure")
        if self.scenario == "provider_failed":
            return AttemptStatus.FAILED, None
        if self.polls[job_id] == 1:
            return AttemptStatus.SUBMITTED, None
        return AttemptStatus.SUCCEEDED, "simulated_artifact_" + job_id


async def step(journal: Journal, gateway: SimulatedGateway, job_id: str) -> Attempt:
    """Perform at most one simulated external action. Never submit from SUBMITTING/UNKNOWN."""
    previous = journal.get(job_id)
    if previous.status == AttemptStatus.READY:
        claimed = previous.claim()
        if not journal.cas(previous, claimed):
            return journal.get(job_id)
        try:
            receipt = await gateway.submit(job_id)
        except GatewayError:
            journal.cas(claimed, claimed.uncertain())
        else:
            if gateway.scenario == "interrupted":
                # Model a worker disappearing after acceptance but before saving the receipt.
                return journal.get(job_id)
            journal.cas(claimed, claimed.accepted(receipt))
    elif previous.status == AttemptStatus.SUBMITTED:
        assert previous.remote_id is not None
        try:
            status, artifact = await gateway.poll(job_id, previous.remote_id)
        except GatewayError:
            # A read failure says nothing about the remote job's final state.
            return journal.get(job_id)
        updated = previous.observe(previous.remote_id, status, artifact)
        if updated != previous:
            journal.cas(previous, updated)
    return journal.get(job_id)


def recover_stopped_worker(journal: Journal, job_id: str) -> Attempt:
    """Simulation only: caller has established no submitting worker is still active."""
    previous = journal.get(job_id)
    if previous.status == AttemptStatus.SUBMITTING:
        journal.cas(previous, previous.uncertain())
    return journal.get(job_id)


async def run(scenario: Scenario = "success") -> dict:
    if scenario not in SCENARIOS:
        raise ValueError("Unknown offline scenario")
    settings = Settings(
        _env_file=None, env="test", llm_provider="fake", storage_backend="memory",
        api_keys="", prompt_version="v2", quality_review="off", asset_inspection=False,
        admission_enabled=False, metrics_enabled=False, gateway_base_url=None, gateway_api_key=None,
        max_duration_seconds=120, default_duration_seconds=15, max_shots=12,
    )
    container = build_container(settings)
    try:
        plan = await container.plans.create(TENANT, IdeaRequest(
            idea="A stationary ceramic cup in soft window light.",
            target_model="seedance-2.0", duration_seconds=18,
        ))
        project = await container.projects.create(TENANT, plan.id)
        ids = [shot.job.id for shot in project.shots]
        journal = Journal(ids)
        gateway = SimulatedGateway(scenario)
        # Rehearse in timeline order, stop on the first unresolved/failed shot.
        for job_id in ids:
            for _ in range(4):
                state = await step(journal, gateway, job_id)
                if state.status == AttemptStatus.SUBMITTING:
                    state = recover_stopped_worker(journal, job_id)
                if state.status in (AttemptStatus.SUCCEEDED, AttemptStatus.FAILED, AttemptStatus.UNKNOWN):
                    break
            if state.status != AttemptStatus.SUCCEEDED:
                break
        stored = await container.projects.get(TENANT, project.id)
        return {
            "mode": "offline_simulation",
            "scenario": scenario,
            "shot_count": len(ids),
            "duration_seconds": project.duration_seconds,
            "states": [journal.get(job_id).status.value for job_id in ids],
            "simulated_submissions": sum(gateway.submissions.values()),
            "simulated_polls": sum(gateway.polls.values()),
            "duplicate_submissions": sum(max(0, count - 1) for count in gateway.submissions.values()),
            "stored_jobs_still_blocked": all(shot.job.status == "blocked" for shot in stored.shots),
            "live_dispatch": False,
        }
    finally:
        await container.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, default="success")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.scenario)), indent=2))


if __name__ == "__main__":
    main()
