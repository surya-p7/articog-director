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
console.log("Offline Studio-to-Director smoke passed; project jobs remain blocked.");
