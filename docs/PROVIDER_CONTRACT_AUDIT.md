# Provider and Gateway contract audit — 2026-12-06

The V2 planning foundation is merged. Provider documentation and the Director registry are
different sources of truth: a provider feature is not automatically an exposed Gateway route.

## Documentation evidence

Official BytePlus ModelArk search extracts from the [model list](https://docs.byteplus.com/en/docs/modelark/model-list),
[release announcement](https://docs.byteplus.com/en/docs/modelark/model-release-announcement),
[Create task API](https://docs.byteplus.com/en/docs/modelark/create-video-generation-task-api)
and [2.5 tutorial](https://docs.byteplus.com/en/docs/modelark/seedance-2-5) identify both
registered provider model IDs. Full-page retrieval was unavailable; the evidence snapshot
records only supported extracts, not an exhaustive contract.

| Model | Registered maximum duration | Documented maximum | Registered image references | Documented image references |
| --- | --- | --- | --- | --- |
| Seedance 2.5 | 15s | 30s | 0 | 30 |
| Seedance 2.0 | 15s | 15s | 9 | 9 |

Provider documentation also lists first-frame generation for 2.0; 2.5 supports first/last,
reference generation and 4K, which the Director registry does not expose. Editing and
extension are separate future capabilities. The provider's 50 total omni asset limit is
not equivalent to the 30 image limit. Some limits depend on mode or input asset properties.
Do not infer new Gateway routes or expand the registry from this evidence.

## Offline contract handoff

    python -m director.evaluation.contracts --output evaluation/results/contracts.json

The report lists gaps and synthetic payload examples for every current registered route.
All Gateway routes are unverified unless supplied route evidence is present.
The tool never makes network requests or authorizes dispatch. Never send benchmark.invalid
assets to a provider.

The Gateway team should supply the repository URL and enable read access, or provide a
redacted route manifest from a pinned revision. The optional --gateway-evidence accepts JSON:

    {
      "revision": "actual-gateway-commit",
      "source": "path to inspected gateway route definitions",
      "routes": [
        {
          "path": "/api/v1/seedance-2.5-text-to-video",
          "provider_model": "dreamina-seedance-2-5-260628",
          "mode": "text_to_video",
          "required_payload_fields": ["prompt", "duration"],
          "accepted_payload_fields": ["prompt", "duration", "aspect_ratio", "resolution", "generate_audio"],
          "min_duration": 4,
          "max_duration": 15,
          "resolutions": ["480p", "720p", "1080p"],
          "max_reference_images": 0
        }
      ]
    }

This is an illustrative schema example, NOT inspected Gateway evidence. A match means
only consistency with the supplied manifest, not actual provider acceptance.

## Release gates

1. Inspect Gateway source and pin its revision; confirm endpoint paths, provider model mapping,
   request validation, image ordering, per-mode limits and output fields.
2. Resolve authenticated tenant/credit attribution, idempotency and result polling semantics.
3. Verify provider API mode-specific constraints and prompt guide; record sources.
4. Use approved staging fixtures to test successful and rejected requests, without real customer assets.
5. Obtain explicit credit budget approval before submitting video jobs. Compare matched outputs
   using the protocol in evaluation/README.md.

Director's current payload checks are internal only. Neither Gateway source nor live integration
was accessible for this audit. No credentials or production endpoints have been probed.


## PR 16: legacy transport safety before integration

The existing HttpGatewayClient remains unwired. Its legacy endpoint conventions and
bearer credential are not evidence of verified tenant-aware service authentication.
The transport now rejects unsafe path segments, does not follow redirects, has a total
request deadline, and bounds uncompressed JSON response buffering. It sanitizes upstream
errors and never automatically retries a POST. Once a submission reaches the transport,
HTTP errors, timeouts and malformed receipts are treated conservatively as
gateway_outcome_unknown; do not resubmit on that error. Caller cancellation can also
leave an uncertain outcome. Injected HTTP clients are caller-owned and must not be
configured with automatic submission retries.

Before wiring this into a worker, inspect the actual Gateway repository and agree on:
- Trusted service identity plus authenticated end-user/tenant and credit ownership.
- Idempotency key scope, duplicate responses and lookup by stable operation identity.
- Explicit submission error guarantees (definitely not accepted versus uncertain).
- Authoritative job status/result schema, polling limits and cancellation semantics.
- Asset authorization, signed URL lifetime, refunds and callback authentication.

These are integration requirements, not assumed Gateway behavior. Do not enable dispatch
until reviewed and tested against a pinned Gateway revision. No schema changes, new
network routes, live calls or service-auth assumptions are introduced by PR 16.
