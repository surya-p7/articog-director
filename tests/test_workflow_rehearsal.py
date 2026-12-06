import asyncio

import pytest

from director.domain.execution import Attempt, AttemptStatus
from director.evaluation.workflow_rehearsal import (
    Journal,
    SimulatedGateway,
    recover_stopped_worker,
    run,
    step,
)


@pytest.mark.parametrize(("scenario", "first_state"), [
    ("success", "succeeded"),
    ("lost_receipt", "unknown"),
    ("interrupted", "unknown"),
    ("poll_error", "succeeded"),
    ("provider_failed", "failed"),
])
async def test_rehearsal_scenarios(scenario, first_state):
    report = await run(scenario)
    assert report["mode"] == "offline_simulation"
    assert not report["live_dispatch"]
    assert report["stored_jobs_still_blocked"]
    assert report["duplicate_submissions"] == 0
    assert report["states"][0] == first_state
    if first_state == "succeeded":
        assert report["states"] == ["succeeded"] * report["shot_count"]
        assert report["simulated_submissions"] == report["shot_count"]
    else:
        assert report["states"][1:] == ["ready"] * (report["shot_count"] - 1)
        assert report["simulated_submissions"] == 1


async def test_concurrent_steps_claim_once():
    journal = Journal(["job"])
    gateway = SimulatedGateway("success")
    await asyncio.gather(*(step(journal, gateway, "job") for _ in range(10)))
    assert journal.get("job").status == AttemptStatus.SUBMITTED
    assert gateway.submissions["job"] == 1
    await step(journal, gateway, "job")
    await step(journal, gateway, "job")
    assert journal.get("job").status == AttemptStatus.SUCCEEDED
    await step(journal, gateway, "job")
    assert gateway.submissions["job"] == 1
    assert gateway.polls["job"] == 2


async def test_lost_receipt_cannot_be_retried():
    journal = Journal(["job"])
    gateway = SimulatedGateway("lost_receipt")
    assert (await step(journal, gateway, "job")).status == AttemptStatus.UNKNOWN
    assert (await step(journal, gateway, "job")).status == AttemptStatus.UNKNOWN
    assert gateway.submissions["job"] == 1
    assert not gateway.polls


async def test_interrupted_submission_is_not_reclaimed():
    journal = Journal(["job"])
    gateway = SimulatedGateway("interrupted")
    assert (await step(journal, gateway, "job")).status == AttemptStatus.SUBMITTING
    assert (await step(journal, gateway, "job")).status == AttemptStatus.SUBMITTING
    assert recover_stopped_worker(journal, "job").status == AttemptStatus.UNKNOWN
    assert (await step(journal, gateway, "job")).status == AttemptStatus.UNKNOWN
    assert gateway.submissions["job"] == 1


def test_stale_update_and_illegal_transitions():
    journal = Journal(["job"])
    initial = journal.get("job")
    claimed = initial.claim()
    assert journal.cas(initial, claimed)
    assert not journal.cas(initial, initial.claim())
    submitted = claimed.accepted("receipt")
    assert journal.cas(claimed, submitted)
    assert not journal.cas(claimed, claimed.uncertain())
    with pytest.raises(ValueError):
        submitted.claim()
    with pytest.raises(ValueError):
        submitted.observe("other", AttemptStatus.SUCCEEDED, "artifact")
    with pytest.raises(ValueError):
        submitted.observe("receipt", AttemptStatus.SUCCEEDED)
    with pytest.raises(ValueError):
        submitted.observe("receipt", AttemptStatus.FAILED, "artifact")
    finished = submitted.observe("receipt", AttemptStatus.SUCCEEDED, "artifact")
    assert journal.cas(submitted, finished)
    with pytest.raises(ValueError):
        finished.observe("receipt", AttemptStatus.FAILED)
    with pytest.raises(ValueError):
        Attempt("job").accepted("receipt")
