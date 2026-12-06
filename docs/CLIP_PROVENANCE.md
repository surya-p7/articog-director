# Local clip inventory and reuse comparison (PR 29)

This is an operator-only tool for a private directory of trusted, rights-cleared
clips and saved plan/project JSON obtained through authorized Director requests.
It never changes project records, copies clips into a new project, dispatches
jobs or grants permission to reuse a media asset. It does not authenticate the
operator, tenant, provider or generation receipt. Production reuse is blocked.

Record a complete source clip inventory (fixed names shot_001.mp4 etc.):

    python -m director.media.provenance record --plan source-plan.json --project source-project.json --clips-dir ./clips --output inventory.json

Each record includes the source job ID, SHA-256 of the recorded generation
inputs, SHA-256 of the local clip bytes and byte count. The plan and project
timelines must agree. The recorder probes video stream duration against the
shot timeline, then rechecks the file hash. This is not full video decoding or
artifact authentication. The inventory includes a digest of the source plan.

Compare against a saved direct targeted revision and its separate draft project:

    python -m director.media.provenance compare --plan source-plan.json --project source-project.json --child-plan child-plan.json --child-project child-project.json --inventory inventory.json --clips-dir ./clips --output reuse-report.json

The explicitly revised shot always requires replacement. Other shots are reuse
candidates only if their recorded input fingerprints are identical and the local
source clip still matches the inventory hash and size. Changed input settings,
missing, modified or unreadable files are marked replacement_required. The
source inventory must match the source plan/project and shot/job identities.
The canonical version-1 fingerprint covers the request (including asset
metadata/URLs), resolved parameters, brief, style, characters, scene context,
shot fields, compiled prompt/payload/warnings, model profile and observations.
No raw payloads or URLs are copied into the inventory. Signed URL changes may
invalidate candidates conservatively; unchanged URLs do not establish unchanged
asset contents. Provider defaults, actual artifact origin, generated keyframes
and content continuity are not verified. Every shot still needs continuity
review. A checksum is not a signature; an edited or fabricated inventory is
not a trusted attestation.

The CLI uses exclusive JSON output creation, bounded JSON/clip sizes, fixed
filenames, no symlink leaf inputs, and a 120-second inspection allowance.
The local media trust caveats in LOCAL_PREVIEW.md apply, including filesystem
races, decoder vulnerabilities and disk limits. Recheck file integrity at the
point of future use. Do not process customer uploads or shared writable folders.
No database migration, API endpoint, paid call, cloud download, artifact copying
or automatic clip reuse. The next production step requires authorized Gateway
receipts, immutable artifact versions, tenant ownership and an isolated worker.
