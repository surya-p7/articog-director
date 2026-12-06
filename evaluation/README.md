# Director evaluation protocol (v1)

This is a synthetic, development benchmark, not a held-out customer dataset. It contains 100
requests: 20 product, 20 cinematic, 15 UGC, 15 continuity, 10 fashion, 10 conditioning,
10 edge cases. Placeholder asset URLs use benchmark.invalid and must never be submitted
to a video provider. The fake provider does not evaluate creative quality.

## Run offline (no credentials or network)
From the repository root, install the dev extra, then run:

    python -m director.evaluation.benchmark --revision "$(git rev-parse HEAD)" --output evaluation/results/offline.json

This compares raw, generic (fake pass-through), V1 and V2. Raw/generic are only available for
asset-free single-clip requests within registered duration bounds. V1/V2 may produce multiple
shots. The report separates skipped, rejected and failed cases; expected negative tests are
not counted as successful plans. Payload checks are against the internal registry only.
Required-image presence is a URL-coverage check, not proof of per-shot fidelity.
Latency includes failed attempts; fake latency is not live service performance.

## Real LLM prompt benchmark (billable, explicit opt-in)
Configure a real provider and its SDK as documented in the main README. Use a small
explicit case limit and separate output file:

    python -m director.evaluation.benchmark --allow-live-llm --limit 5 --revision "$(git rev-parse HEAD)" --output evaluation/results/live.json

Repeat with --quality-review auto and a fresh output path for the critic ablation.
Use a clean pinned checkout and fixed provider/model settings. The supplied revision is
caller-provided; the dataset SHA-256 is computed. No keys are exported, but report contents
include prompts and payloads; keep them private and never use customer data without consent.
The report counts logical provider calls and requested output allowances, not billed tokens
or SDK retries. Real providers may be stochastic. Use repeat runs and a separate held-out set
before product claims. Offline mode does not export a generation manifest.

## Video benchmark (manual execution)
Live-LLM results export comparable four-arm single-clip text-to-video jobs only, with identical
registered model, endpoint, resolution, duration, ratio and audio settings. Multi-shot and
asset cases are deliberately excluded from this matched export; design separate experiments
for them. Gateway auth, credit authorization and live provider contracts are not verified,
so this code never submits or polls video jobs. Validate contracts and get budget approval first.

Use identical generation settings and matched seeds where supported, randomize/blind arm labels,
record all attempts including failures, and use independent human reviewers. Prespecify the
acceptance rubric (intent, visual quality, continuity, each 1–5; accept only if all required
criteria are satisfied), repeat count and stopping rule. Adjudicate one outcome per attempt.
Use director.evaluation.human.VideoOutcomes to validate and summarize outcome records.
Costs supplied by the experimenter should include every video attempt, including rejected ones;
the summary excludes LLM prompt fees unless recorded separately. Compare only matched cohorts,
report sample sizes and uncertainty, and do not interpret critic acceptance as video quality.
No measured video outcomes are included in this PR.
