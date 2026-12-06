# Studio integration reference (PR 22)

The Studio repository is not connected. This reference client lives in Director
and exercises its real HTTP API against a disposable fake-provider service. It is
not a deployed Next.js integration, browser SDK, or an authorization solution.

## Server boundary

Use the Node.js 22+ server runtime. Copy examples/studio/director-client.mjs
into a server-only module in Studio and put import "server-only" in the Next.js
wrapper. Never import it into a Client Component or expose its credentials via
NEXT_PUBLIC_* variables. The trusted Studio backend must authenticate the user,
check workspace membership and choose that workspace's Director API key from a
server-side secret store. Do not accept the key, tenant, or base URL from the
browser. Director currently authenticates tenant keys, not individual workspace
members. A shared tenant key across unrelated workspaces breaks isolation.

Construct a client with a trusted configured base URL and the selected key.
Only HTTPS origins are accepted, except loopback HTTP for local development.
Do not expose Director directly to browser traffic. Validate customer input and
authorize asset IDs/URLs independently; the existing plan API does not establish
ownership of arbitrary supplied assets. Never forward raw upstream plan payloads
or errors to a browser. Select the fields needed for the workspace UI, escape
creative text, and keep provider payloads and signed URLs server-side.

## API flow

1. listModels(): display registered capabilities (not verified provider availability).
2. createPlan(body, operationKey): persist a UUID and the exact authorized request
   in Studio before the first call. Reuse both if the response is lost.
3. getPlan(planId): retrieve the saved plan within the same authenticated tenant.
4. recompilePlan(planId, targetModel, newOperationKey): a distinct operation,
   returning a new immutable plan. No LLM call; incompatible timelines may fail.
5. createProject(planId): returns the existing draft for that plan or creates one.
6. getProject(projectId): display the timeline and blocked generation job states.

The reference client does not retry automatically. A timeout, malformed response
or transport error does not establish that the operation failed. On a 429 or
idempotency_pending, Studio may retry the same request/key with bounded backoff.
Do not automatically create a new key on idempotency_failed or conflict.
A failed or indefinitely pending operation requires reconciliation. Project
creation is naturally idempotent per plan. Memory storage loses records on restart;
use PostgreSQL for durable replay. See IDEMPOTENCY.md and PROJECTS.md.

Errors expose a bounded code, HTTP status (if known), local request correlation ID
and numeric Retry-After (if supplied). No raw response body or provider error is
returned in exceptions. The client limits response buffering, uses a total
fetch/read deadline and forbids redirects. Response shape checks are deliberately
minimal, not a full generated type/schema validator. Adjust the deadline to the
deployment's actual request limits. Long-running synchronous planning may exceed
Studio hosting timeouts; asynchronous plan creation is still a separate milestone.
No generation method exists. A draft project is not a completed video.

## Run the disposable smoke test

From a clean local development environment with dependencies installed, run:

    DIRECTOR_ENV=test DIRECTOR_LLM_PROVIDER=fake DIRECTOR_PROMPT_VERSION=v2 DIRECTOR_API_KEYS=acme:key-acme,beta:key-beta DIRECTOR_STORAGE_BACKEND=memory uvicorn director.main:app --host 127.0.0.1 --port 18001

In another terminal:

    node --test examples/studio/director-client.test.mjs
    node examples/studio/offline-smoke.mjs

Do not run the smoke against an existing or live service. It uses fixed synthetic
credentials and loopback address. The CI test job starts its own disposable server
and checks actual HTTP plan creation, idempotent replay/conflict, retrieval,
recompile, project creation/replay and cross-tenant denials. The six Node unit
tests use mocked fetch only. No new JS package dependency or database migration.

## Remaining integration gates

Grant Studio and Gateway repository access, verify session/workspace authorization,
build the server-side wrapper and UX, verify Gateway service auth, asset ownership,
billing and job lifecycle. Then run a controlled live prompt benchmark and approved
staging generation. Production jobs are still blocked.
