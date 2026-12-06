// Run ONLY against the disposable fake-provider loopback server from CI/docs.
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { DirectorClient } from "./director-client.mjs";

// Fixed address and synthetic keys prevent this script from targeting production.
const baseUrl = "http://127.0.0.1:18001";
const acme = new DirectorClient({ baseUrl, apiKey: "key-acme", timeoutMs: 10000 });
const beta = new DirectorClient({ baseUrl, apiKey: "key-beta", timeoutMs: 10000 });
const models = await acme.listModels();
assert.ok(models.some(model => model.id === "seedance-2.0"));
const body = { idea: "A ceramic mug on a linen table in soft morning light.",
  target_model: "seedance-2.0", duration_seconds: 6 };
const key = randomUUID();
const plan = await acme.createPlan(body, key);
assert.equal(plan.meta.llm_provider, "fake", "Use only a disposable fake-provider Director");
assert.equal((await acme.createPlan(body, key)).id, plan.id);
assert.deepEqual(await acme.getPlan(plan.id), plan);
await assert.rejects(beta.getPlan(plan.id), { code: "not_found" });
await assert.rejects(acme.createPlan({ ...body, idea: "Different idea" }, key), { code: "idempotency_conflict" });
const child = await acme.recompilePlan(plan.id, "seedance-2.5", randomUUID());
assert.notEqual(child.id, plan.id);
assert.equal(child.meta.recompiled_from, plan.id);
const project = await acme.createProject(plan.id);
assert.deepEqual(await acme.createProject(plan.id), project);
assert.deepEqual(await acme.getProject(project.id), project);
await assert.rejects(beta.getProject(project.id), { code: "not_found" });
await assert.rejects(beta.createProject(plan.id), { code: "not_found" });
const frames = await acme.getKeyframes(plan.id);
assert.equal(frames.duration_seconds, 6);
assert.equal(frames.generation_enabled, false);
await assert.rejects(beta.getKeyframes(plan.id), { code: "not_found" });
const patch = { shot_index: 1, camera: "Locked close-up at eye level" };
const revisionKey = randomUUID();
const revised = await acme.reviseShot(plan.id, patch, revisionKey);
assert.equal(revised.meta.revised_from, plan.id);
assert.equal(revised.meta.llm_execution.logical_calls, 0);
assert.deepEqual(await acme.reviseShot(plan.id, patch, revisionKey), revised);
await assert.rejects(acme.reviseShot(plan.id, { ...patch, camera: "Wide shot" }, revisionKey),
  { code: "idempotency_conflict" });
await assert.rejects(beta.reviseShot(plan.id, patch, randomUUID()), { code: "not_found" });
assert.deepEqual(await acme.getPlan(plan.id), plan);
assert.equal((await acme.getKeyframes(revised.id)).shots[0].camera_context, patch.camera);
const revisedProject = await acme.createProject(revised.id);
assert.notEqual(revisedProject.id, project.id);
assert.ok(revisedProject.shots.every(s => s.job.status === "blocked"));
console.log("Offline Studio-to-Director smoke passed, including keyframes and revisions; jobs remain blocked.");
