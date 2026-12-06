# Offline end-to-end video demo (PR 30)

Run from a clean development environment with Director installed and patched FFmpeg,
ffprobe and libx264 available:

    python -m director.evaluation.video_demo --output-dir ./local-video-demo

The output directory must not already exist; its parent must exist. The demo
uses explicit fake-LLM/memory settings and a fixed synthetic 18-second, three-shot
idea. It does not use customer inputs, invoke a live LLM, contact Gateway or
write to PostgreSQL. It creates source and revised plan/project/keyframe JSON,
synthetic colored MP4 clips and tone WAVs, clip inventories and a reuse report.

The second shot is revised through PlanService. Two identical fixture clips
are explicitly copied and the second is replaced with a yellow clip. Source and
target inventories verify their checksums. This fixture-only copy is not a
production artifact authorization or automatic reuse policy. Both complete
timelines are assembled with normalized shot audio, music/narration test tones,
gains, fades and ducking. The outputs are source-preview.mp4 and
revised-preview.mp4, with report.json written only after successful verification.
All persisted in-memory job records remain blocked. The files remain local;
partial demo files may remain after failure, so inspect or remove the failed
directory yourself before a rerun. No overwrite or automatic deletion.

The integration test decodes video pixels from both previews and checks unchanged
outer shots and the changed middle shot, audio presence, duration, report and
overwrite refusal. This validates component wiring, not visual quality, model
generation, provider billing, workspace authorization or production delivery.
The local trust restrictions in LOCAL_PREVIEW.md still apply.

PR 30 also corrects the ASYNC221 violation in PR 29's media fixture by running
subprocess work off the event loop. Real Gateway and Studio repository access,
authorized artifact retrieval, live evaluation and staging generation remain
release prerequisites.
