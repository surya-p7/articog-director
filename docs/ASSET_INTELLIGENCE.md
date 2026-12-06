# Asset inspection integration boundary

Install the optional vision extra and choose a verified vision-capable LLM model. The feature
is off by default. A deployment must supply an AssetResolver to build_container and pass
authenticated tenant context through PlanService. The stock app intentionally has no storage
implementation: enabling DIRECTOR_ASSET_INSPECTION=true without an injected resolver fails
at startup. Do not implement the resolver as a fetch of the caller's Asset.url.

The resolver must authenticate storage requests, verify tenant/object ownership, enforce
max_bytes while reading, return the same canonical generation URL as the request, and avoid
logging signed URLs or image data. A resolver cannot be selected by API clients. Asset IDs
must be mapped to authoritative tenant-owned object IDs in the integration layer. If a
resolver needs HTTP, use a fixed trusted storage service and enforce network/redirect policy.
The engine compares the returned tenant ID, asset ID and canonical URL as defense in depth;
these checks do not themselves prove ownership of the underlying object.

Image inspection sends normalized pixels to the configured provider. Obtain authorization
and consent, review retention/data processing, verify exact provider/model support and
configure appropriate infrastructure limits before production. The normalization limit is
per request; it does not replace concurrency controls or sandboxed decoding. No pixel data
is placed in plan metadata, but observations and prompts may contain personal or proprietary
visual details. Apply tenant isolation and retention to them. Do not interpret descriptions
as identity verification or guaranteed accurate image analysis. No live provider calls were
performed. Provider transport formats: https://developers.openai.com/api/docs/guides/images-vision?api-mode=chat
and https://platform.claude.com/docs/en/build-with-claude/vision .
