# Keyframe briefs and continuity review (PR 24)

GET /v1/plans/{plan_id}/keyframes derives a stable read-only still-frame planning
document from an authenticated tenant's saved V2 plan. V1 plans return plan_invalid
(422); unknown or other-tenant plans return 404. The endpoint does not write to
storage or call an LLM, image model, or Gateway.

Each shot includes its exact timeline offsets, existing visual description, camera
context, composition, lighting, matched character descriptions and planned image
reference IDs. Opening and ending briefs carry the corresponding temporal moment
and continuity state where present; absent details remain null. A supplied boundary
frame is identified by its asset ID and marked supplied_image rather than a new
still_to_design. The response retains the plan's aspect ratio, style, palette,
identity constraints and must-avoid requirements. It does not copy structured
asset URLs, video payloads, audio or voiceover. Free-text creative fields are
unchanged and may themselves contain sensitive content; keep this API server-side.

The references reflect the creative plan's bindings, not a promise that every
reference was accepted by the video compiler. No new asset IDs or provider
endpoints are invented. The existing [[asset:ID]] tokens remain creative references,
not image-provider syntax. A later image compiler must resolve authorized assets
and render a still-image-specific prompt, respecting the selected provider's
capabilities. Character matching uses the existing name/bound-asset convention;
it is not visual detection. The returned frame IDs are stable within this plan
only, not globally unique artifact IDs.

Boundary reviews include the preceding shot's outgoing and next shot's incoming
state, scene-change flag, and preceding transition context. states_available means
only that both descriptions exist; state_missing means at least one is absent.
Neither status validates continuity, and identical text does not authorize reusing
the same frame. automatic_reuse is always false. Different framing, intentional
cuts, and scene changes may require distinct images. No visual comparison or
provider compatibility assessment is attempted.

The initial policy proposes both opening and ending briefs for every shot, not
two compulsory paid image generations. Select actual frames only after verified
Gateway contracts, tenant asset authorization, generation-mode compatibility
and a budget decision. Do not replace user-supplied boundary frames automatically.
Production jobs remain blocked. No schema migration is required.
