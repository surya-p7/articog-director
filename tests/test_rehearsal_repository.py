from dataclasses import replace

from director.domain.execution import AttemptStatus


async def test_memory_rehearsal_attempt_is_scoped_and_cannot_reset(app, idea_model):
    c = app.state.container
    plan = await c.plans.create("tenant", idea_model)
    project = await c.projects.create("tenant", plan.id)
    job = project.shots[0].job.id
    assert await c.repo.init_rehearsal_attempt("other", job) is None
    assert await c.repo.init_rehearsal_attempt("tenant", "missing") is None
    initial = await c.repo.init_rehearsal_attempt("tenant", job)
    claimed = initial.claim()
    assert not await c.repo.cas_rehearsal_attempt("tenant", initial, replace(claimed, remote_id="forged"))
    assert await c.repo.cas_rehearsal_attempt("tenant", initial, claimed)
    assert not await c.repo.cas_rehearsal_attempt("tenant", initial, claimed)
    assert await c.repo.init_rehearsal_attempt("tenant", job) == claimed
    submitted = claimed.accepted("simulated_receipt")
    assert await c.repo.cas_rehearsal_attempt("tenant", claimed, submitted)
    complete = submitted.observe("simulated_receipt", AttemptStatus.SUCCEEDED, "simulated_artifact")
    assert await c.repo.cas_rehearsal_attempt("tenant", submitted, complete)
    assert not await c.repo.cas_rehearsal_attempt("tenant", complete, replace(initial, revision=4))
    assert await c.repo.get_rehearsal_attempt("tenant", job) == complete
    assert await c.repo.get_rehearsal_attempt("other", job) is None
    assert await c.projects.get("tenant", project.id) == project
