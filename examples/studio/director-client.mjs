// Server-side reference only. In Next.js, import "server-only" from the wrapper.
// No browser session/tenant authorization is implemented here.
import { randomUUID } from "node:crypto";

const ID = /^[A-Za-z0-9_-]{1,80}$/;
const KEY = /^[A-Za-z0-9._~-]{1,128}$/;
const CODES = new Set([
  "unauthorized", "not_found", "unsupported_model", "plan_invalid", "validation_error",
  "llm_error", "llm_output_invalid", "plan_deadline_exceeded", "plan_budget_exceeded",
  "stage_failed", "storage_unavailable", "plan_conflict", "invalid_idempotency_key",
  "idempotency_conflict", "idempotency_pending", "idempotency_failed", "admission_rejected",
  "request_too_large", "invalid_content_length", "request_body_timeout",
  "unsupported_content_encoding", "internal_error",
]);

export class DirectorError extends Error {
  constructor(code, { status = null, requestId = null, retryAfterSeconds = null } = {}) {
    super("Director request failed: " + code);
    this.name = "DirectorError";
    this.code = code;
    this.status = status;
    this.requestId = requestId;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

function safeId(id) {
  if (typeof id !== "string" || !ID.test(id) || /[\r\n]/.test(id)) {
    throw new TypeError("Invalid Director identifier");
  }
  return id;
}

function safeKey(key) {
  if (typeof key !== "string" || !KEY.test(key) || /[\r\n]/.test(key)) {
    throw new TypeError("A stable idempotency key is required");
  }
  return key;
}

function originFrom(value) {
  const url = new URL(value);
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if ((url.protocol !== "https:" && !(url.protocol === "http:" && loopback))
      || url.username || url.password || url.pathname !== "/" || url.search || url.hash) {
    throw new TypeError("Use a trusted HTTPS Director origin (HTTP loopback only for development)");
  }
  return url.origin;
}

async function readJSON(response, maxBytes) {
  const reader = response.body?.getReader();
  if (!reader) throw new Error("Missing body");
  const chunks = [];
  let bytes = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      if (bytes > maxBytes) {
        // Do not wait on a potentially stalled cancellation.
        void reader.cancel().catch(() => {});
        throw new Error("Response too large");
      }
      chunks.push(value);
    }
    return JSON.parse(Buffer.concat(chunks, bytes).toString("utf8"));
  } finally {
    reader.releaseLock();
  }
}

function retryAfter(response) {
  const value = response.headers.get("retry-after");
  return value && /^[0-9]{1,6}$/.test(value) ? Number(value) : null;
}

function object(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function planShape(value) {
  return object(value) && typeof value.id === "string" && ID.test(value.id)
    && object(value.params) && Array.isArray(value.prompts) && object(value.treatment);
}

function projectShape(value) {
  return object(value) && typeof value.id === "string" && ID.test(value.id)
    && typeof value.plan_id === "string" && ID.test(value.plan_id)
    && value.status === "draft" && Array.isArray(value.shots) && value.shots.length > 0
    && value.shots.every(s => object(s) && object(s.job) && s.job.status === "blocked");
}

function keyframeShape(value, planId) {
  if (!object(value) || value.plan_id !== planId || value.version !== "1"
      || value.generation_enabled !== false || !Number.isSafeInteger(value.duration_seconds)
      || value.duration_seconds < 1 || value.duration_seconds > 120
      || !Array.isArray(value.shots) || value.shots.length < 1 || value.shots.length > 60
      || !Array.isArray(value.boundaries) || value.boundaries.length !== value.shots.length - 1) {
    return false;
  }
  let cursor = 0;
  for (const [i, shot] of value.shots.entries()) {
    if (!object(shot) || shot.shot_index !== i + 1 || shot.start_seconds !== cursor
        || !Number.isSafeInteger(shot.end_seconds) || shot.end_seconds <= cursor
        || !Number.isSafeInteger(shot.scene_index) || shot.scene_index < 1) return false;
    for (const position of ["opening", "ending"]) {
      const frame = shot[position];
      if (!object(frame) || frame.position !== position || typeof frame.frame_id !== "string"
          || !["supplied_image", "still_to_design"].includes(frame.source)) return false;
      if (frame.source === "supplied_image" && (typeof frame.supplied_asset_id !== "string"
          || !ID.test(frame.supplied_asset_id))) return false;
      if (frame.source === "still_to_design" && frame.supplied_asset_id !== null) return false;
    }
    cursor = shot.end_seconds;
  }
  return cursor === value.duration_seconds && value.boundaries.every((b, i) =>
    object(b) && b.from_shot === i + 1 && b.to_shot === i + 2
    && b.automatic_reuse === false && ["states_available", "state_missing"].includes(b.status));
}

const PATCH_FIELDS = new Set(["description", "camera", "lighting", "composition", "motion", "temporal_direction"]);

function safePatch(patch) {
  if (!object(patch) || !Number.isSafeInteger(patch.shot_index) || patch.shot_index < 1 || patch.shot_index > 60
      || Object.keys(patch).some(k => k !== "shot_index" && !PATCH_FIELDS.has(k))
      || !Object.entries(patch).some(([k, v]) => PATCH_FIELDS.has(k) && v !== null && v !== undefined)) {
    throw new TypeError("A nonempty creative shot patch is required");
  }
  return patch;
}

export class DirectorClient {
  #origin;
  #key;
  #fetch;
  #timeoutMs;
  #maxBytes;

  constructor({ baseUrl, apiKey, timeoutMs = 210000, maxResponseBytes = 4 * 1024 * 1024, fetchImpl = fetch }) {
    this.#origin = originFrom(baseUrl);
    if (typeof apiKey !== "string" || !apiKey.trim() || /[\r\n]/.test(apiKey)) {
      throw new TypeError("A server-side tenant API key is required");
    }
    if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 600000
        || !Number.isSafeInteger(maxResponseBytes) || maxResponseBytes < 1 || maxResponseBytes > 16 * 1024 * 1024) {
      throw new TypeError("Invalid Director client limits");
    }
    this.#key = apiKey;
    this.#fetch = fetchImpl;
    this.#timeoutMs = timeoutMs;
    this.#maxBytes = maxResponseBytes;
  }

  async #request(method, path, { body, idempotencyKey, status = 200, validate } = {}) {
    const requestId = randomUUID();
    const headers = { "X-API-Key": this.#key, "X-Request-ID": requestId, Accept: "application/json" };
    if (idempotencyKey !== undefined) headers["Idempotency-Key"] = safeKey(idempotencyKey);
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const serialized = body === undefined ? undefined : JSON.stringify(body);
    const signal = AbortSignal.timeout(this.#timeoutMs);
    let response;
    try {
      response = await this.#fetch(this.#origin + path, {
        method, headers, body: serialized, signal, redirect: "error", cache: "no-store",
      });
    } catch {
      throw new DirectorError(signal.aborted ? "client_timeout" : "transport_error", { requestId });
    }
    const details = { status: response.status, requestId, retryAfterSeconds: retryAfter(response) };
    let value;
    try {
      value = await readJSON(response, this.#maxBytes);
    } catch {
      throw new DirectorError(signal.aborted ? "client_timeout" : "invalid_response", details);
    }
    if (response.status !== status) {
      const code = value?.error?.code;
      throw new DirectorError(CODES.has(code) ? code : "unexpected_status", details);
    }
    if (!validate(value)) throw new DirectorError("invalid_response", details);
    return value;
  }

  listModels() {
    return this.#request("GET", "/v1/models", { validate: v => Array.isArray(v) && v.every(object) });
  }

  createPlan(body, idempotencyKey) {
    return this.#request("POST", "/v1/plans", {
      body, idempotencyKey: safeKey(idempotencyKey), status: 201, validate: planShape,
    });
  }

  getPlan(id) {
    return this.#request("GET", "/v1/plans/" + safeId(id), { validate: v => planShape(v) && v.id === id });
  }

  recompilePlan(id, targetModel, idempotencyKey) {
    return this.#request("POST", "/v1/plans/" + safeId(id) + "/recompile", {
      body: { target_model: targetModel }, idempotencyKey: safeKey(idempotencyKey),
      status: 201, validate: planShape,
    });
  }

  getKeyframes(id) {
    return this.#request("GET", "/v1/plans/" + safeId(id) + "/keyframes", {
      validate: v => keyframeShape(v, id),
    });
  }

  reviseShot(id, patch, idempotencyKey) {
    return this.#request("POST", "/v1/plans/" + safeId(id) + "/revise-shot", {
      body: safePatch(patch), idempotencyKey: safeKey(idempotencyKey), status: 201,
      validate: v => planShape(v) && v.id !== id && object(v.meta)
        && v.meta.revised_from === id && v.meta.revised_shot_index === patch.shot_index
        && v.meta.quality?.status === "not_reassessed",
    });
  }

  createProject(planId) {
    return this.#request("POST", "/v1/projects", {
      body: { plan_id: safeId(planId) }, status: 201,
      validate: v => projectShape(v) && v.plan_id === planId,
    });
  }

  getProject(id) {
    return this.#request("GET", "/v1/projects/" + safeId(id), { validate: v => projectShape(v) && v.id === id });
  }
}
