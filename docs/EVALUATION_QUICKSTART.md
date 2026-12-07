# Standalone Director evaluation quickstart (PR 35)

This is the consolidated operator workflow for evaluating the Director package,
not a deployed customer service. It reuses the existing plan engine, MuAPI
pilot/batch journals, bounded downloader and verified local assembler.

## Installation and secrets

In a clean Python 3.11+ environment, install with `pip install -e '.[openai]'`
(or the anthropic extra) and install patched FFmpeg/ffprobe with libx264.
The executable is `articog-evaluate`; `python -m director.evaluation.live_workflow`
is equivalent. Copy .env.example to .env privately. For an OpenRouter trial set:

    DIRECTOR_ENV=local
    DIRECTOR_LLM_PROVIDER=openrouter
    DIRECTOR_LLM_MODEL=your-supported-model-id
    DIRECTOR_OPENROUTER_API_KEY=your-secret
    DIRECTOR_QUALITY_REVIEW=auto
    DIRECTOR_MUAPI_API_KEY=your-secret
    DIRECTOR_ARTIFACT_ALLOWED_HOSTS=independently-verified-exact-delivery-hosts

Never commit the .env or evaluation workspaces. The unified CLI reads the same
Settings configuration from the environment or .env. Lower-level legacy media
commands still read their own process environment. The CLI isolates planning in
memory, forces V2, disables asset inspection and LLM SDK retries, and limits the
maximum shot count using the submission allowance. It records the configured
logical LLM call/output-token allowances in start.json; these are not dollar or
input-token caps. The default provider is fake; select a real provider and an
actually supported model for a creative-quality trial. Live planning requires
--allow-live-llm. The CLI never connects to production storage.

## First evaluation: one 6-second shot

Use a fresh private directory under an existing parent. Start with one text
video to minimize cost. For a free planning rehearsal keep the fake provider
and omit --allow-live-llm. For real creative planning:

    articog-evaluate start --run-dir ./pilot-run --idea "A cinematic ceramic mug in warm morning light" --duration 6 --mode text --max-submissions 1 --allow-live-llm

The submission cap restricts the prepared shot count, not the exact LLM output
or dollar cost. The initial pilot supports asset-free Seedance 2.5 V2 plans,
16:9 / 9:16 / 1:1, 480p / 720p / 1080p and provider-default generation audio.
A failed start reserves its directory; inspect it instead of repeating paid
planning unknowingly. The actual plan/project are stored under batch/.

Inspect the exact private request:

    articog-evaluate review --run-dir ./pilot-run --shot 1 --kind video

After checking current provider price/balance and the payload, copy the digest:

    articog-evaluate submit --run-dir ./pilot-run --shot 1 --kind video --approve-job-sha256 <digest>

This authorizes exactly one local claimed POST. Do not delete claims, change
directories to retry uncertain submissions or bypass the provider console.
Check progress and repeat only GET polling while submitted:

    articog-evaluate status --run-dir ./pilot-run
    articog-evaluate poll --run-dir ./pilot-run

After completion inspect the private result URLs, independently confirm actual
provider delivery hosts, and configure the exact allowlist before downloading:

    articog-evaluate download --run-dir ./pilot-run

This creates/verifies downloads.json and resumes bounded downloads. Review the
actual clips in batch/clips/. After verifying their content and continuity:

    articog-evaluate export --run-dir ./pilot-run --attest-reviewed-clips

Use --silent to omit source audio if necessary. Final output:
pilot-run/batch/final.mp4, plus assembly-report.json and local download receipts.
For external WAV music/narration use the existing local media assembly command
with a separate output filename (LOCAL_PREVIEW.md).

## Keyframe-conditioned multi-shot evaluation

Start a fresh run with --mode keyframes, e.g. --duration 18 --max-submissions 6.
This permits at most three images and three videos. Review and approve each
prepared image with --kind image, then poll until complete. Inspect the opening
images at their private result URLs; only after reviewing them:

    articog-evaluate prepare-videos --run-dir ./pilot-run --attest-reviewed-images

Review/approve each newly prepared video, poll, download and export as above.
Actual shot count is chosen by planning within the cap. Status shows the next
action and job digests; review deliberately shows the exact request, possibly
including signed URLs, so use only a private terminal. Status never submits or
polls by itself. The unified submit command stops further submissions if any
recorded batch job is failed or uncertain; reconcile in the provider console.
This is not an automated recovery mechanism. No paid generation is triggered by
start beyond explicitly authorized LLM planning. Each media job needs approval.

## Release boundary

Use a trusted isolated workstation and private stable directories; the local
download/media security limitations in LIVE_MUAPI_PILOT.md apply. No
authenticated provider artifact hash, tenant billing, production worker,
private Gateway or actual Studio integration is introduced. No paid calls
were made in development. CI uses a fake planner, mock HTTP and synthetic MP4
fixtures. Before declaring the package live-validated, perform the single-shot
real-provider trial, record acceptance, costs, latency and output quality, then
run a small matched creative benchmark. Fix observed failures instead of
expanding features speculatively. Actual platform deployment remains dependent
on the real Gateway and Studio contracts.
