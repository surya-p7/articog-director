import assert from "node:assert/strict";
import test from "node:test";
import { DirectorClient, DirectorError } from "./director-client.mjs";

const options = { baseUrl: "https://director.invalid", apiKey: "private-test-key" };
const plan = { id: "plan_test", params: {}, prompts: [], treatment: {} };
const project = { id: "project_test", plan_id: plan.id, status: "draft", shots: [{ job: { status: "blocked" } }] };

test("tenant key, stable operation key, and safe request options", async () => {
  const calls = [];
  const client = new DirectorClient({ ...options, fetchImpl: async (url, init) => {
    calls.push({ url, init });
    return Response.json(plan, { status: 201 });
  } });
  await client.createPlan({ idea: "Example" }, "operation-1");
  await client.createPlan({ idea: "Example" }, "operation-1");
  assert.equal(calls.length, 2);
  for (const { url, init } of calls) {
    assert.equal(url, options.baseUrl + "/v1/plans");
    assert.equal(init.headers["X-API-Key"], options.apiKey);
    assert.equal(init.headers["Idempotency-Key"], "operation-1");
    assert.equal(init.redirect, "error");
    assert.equal(init.cache, "no-store");
  }
  assert.notEqual(calls[0].init.headers["X-Request-ID"], calls[1].init.headers["X-Request-ID"]);
});

test("missing key, unsafe identifiers and origins fail before transport", () => {
  const client = new DirectorClient({ ...options, fetchImpl: () => assert.fail("No fetch expected") });
  assert.throws(() => client.createPlan({ idea: "Example" }), TypeError);
  assert.throws(() => client.getPlan("../other"), TypeError);
  assert.throws(() => client.getProject("x?secret=y"), TypeError);
  assert.throws(() => client.recompilePlan(plan.id, "model", "bad\nkey"), TypeError);
  for (const baseUrl of ["http://remote.invalid", "https://u:p@director.invalid", "https://director.invalid/path"]) {
    assert.throws(() => new DirectorClient({ ...options, baseUrl }), TypeError);
  }
});

test("sanitized rate-limit error; no automatic retry", async () => {
  let calls = 0;
  const client = new DirectorClient({ ...options, fetchImpl: async () => {
    calls++;
    return Response.json({ error: { code: "admission_rejected", message: "private upstream body" } },
      { status: 429, headers: { "Retry-After": "2" } });
  } });
  await assert.rejects(client.createPlan({ idea: "Example" }, "operation-1"), e => {
    assert.ok(e instanceof DirectorError);
    assert.equal(e.code, "admission_rejected");
    assert.equal(e.status, 429);
    assert.equal(e.retryAfterSeconds, 2);
    assert.ok(!e.message.includes("private"));
    return true;
  });
  assert.equal(calls, 1);
});

test("transport errors never expose raw details or retry", async () => {
  let calls = 0;
  const client = new DirectorClient({ ...options, fetchImpl: async () => {
    calls++;
    throw new Error("private credential");
  } });
  await assert.rejects(client.createPlan({ idea: "Example" }, "operation-1"), { code: "transport_error" });
  assert.equal(calls, 1);
});

test("invalid or oversized responses fail closed", async () => {
  const client = new DirectorClient({ ...options, fetchImpl: async () => Response.json({ id: plan.id }) });
  await assert.rejects(client.getPlan(plan.id), { code: "invalid_response" });
  const bounded = new DirectorClient({ ...options, maxResponseBytes: 16,
    fetchImpl: async () => Response.json(plan) });
  await assert.rejects(bounded.getPlan(plan.id), { code: "invalid_response" });
});

test("draft project is not a generated video", async () => {
  const client = new DirectorClient({ ...options, fetchImpl: async () => Response.json(project, { status: 201 }) });
  assert.deepEqual(await client.createProject(plan.id), project);
  const invalid = new DirectorClient({ ...options, fetchImpl: async () => Response.json(
    { ...project, shots: [{ job: { status: "queued" } }] }, { status: 201 },
  ) });
  await assert.rejects(invalid.createProject(plan.id), { code: "invalid_response" });
});


const frame = position => ({
  frame_id: "shot_001_" + position, position, source: "still_to_design", supplied_asset_id: null,
});
const frames = {
  plan_id: plan.id, version: "1", generation_enabled: false, duration_seconds: 6,
  shots: [{ shot_index: 1, scene_index: 1, start_seconds: 0, end_seconds: 6,
    opening: frame("opening"), ending: frame("ending") }],
  boundaries: [],
};

test("keyframe briefs must belong to the requested plan and remain read-only", async () => {
  const client = new DirectorClient({ ...options, fetchImpl: async (url, init) => {
    assert.equal(url, options.baseUrl + "/v1/plans/" + plan.id + "/keyframes");
    assert.equal(init.method, "GET");
    return Response.json(frames);
  } });
  assert.deepEqual(await client.getKeyframes(plan.id), frames);
  for (const value of [
    { ...frames, plan_id: "other" },
    { ...frames, generation_enabled: true },
    { ...frames, duration_seconds: 9 },
    { ...frames, shots: [{ ...frames.shots[0], start_seconds: 1 }] },
  ]) {
    const invalid = new DirectorClient({ ...options, fetchImpl: async () => Response.json(value) });
    await assert.rejects(invalid.getKeyframes(plan.id), { code: "invalid_response" });
  }
});

test("targeted revision sends stable operation key and checks child lineage", async () => {
  const patch = { shot_index: 1, camera: "Locked close-up" };
  const child = { ...plan, id: "plan_child", meta: {
    revised_from: plan.id, revised_shot_index: 1, quality: { status: "not_reassessed" },
  } };
  const client = new DirectorClient({ ...options, fetchImpl: async (url, init) => {
    assert.equal(url, options.baseUrl + "/v1/plans/" + plan.id + "/revise-shot");
    assert.equal(init.method, "POST");
    assert.equal(init.headers["Idempotency-Key"], "revision-key");
    assert.deepEqual(JSON.parse(init.body), patch);
    return Response.json(child, { status: 201 });
  } });
  assert.deepEqual(await client.reviseShot(plan.id, patch, "revision-key"), child);
  const invalid = new DirectorClient({ ...options, fetchImpl: async () => Response.json(
    { ...child, meta: { ...child.meta, revised_from: "other" } }, { status: 201 },
  ) });
  await assert.rejects(invalid.reviseShot(plan.id, patch, "revision-key"), { code: "invalid_response" });
});

test("invalid patch and missing operation key never reach transport", () => {
  const client = new DirectorClient({ ...options, fetchImpl: () => assert.fail("No fetch expected") });
  for (const patch of [
    { shot_index: 0, camera: "Wide" }, { shot_index: 1 },
    { shot_index: 1, camera: null }, { shot_index: 1, camera: "Wide", duration_seconds: 8 },
  ]) {
    assert.throws(() => client.reviseShot(plan.id, patch, "revision-key"), TypeError);
  }
  assert.throws(() => client.reviseShot(plan.id, { shot_index: 1, camera: "Wide" }), TypeError);
  assert.throws(() => client.getKeyframes("../private"), TypeError);
});
