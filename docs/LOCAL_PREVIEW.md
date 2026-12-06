# Local silent video preview (PR 23)

This operator-only CLI joins trusted, already available local video clips in the order
of a saved VideoProject. It does not generate or download clips, execute jobs, update
project status, contact Gateway, upload artifacts, or expose a new API. Jobs remain blocked.

Install a patched FFmpeg build with ffprobe and libx264. Save the project JSON returned
by GET /v1/projects/{project_id} to a private local file. Place each authorized clip in
a private directory using exactly shot_001.mp4, shot_002.mp4, etc. Clip files must
correspond to the intended shots; the utility does not prove artifact identity or tenant
ownership. Do not use customer uploads, shared writable folders or untrusted media.

    python -m director.media.assembly --project project.json --clips-dir ./clips --output ./preview.mp4 --aspect-ratio 16:9

The output directory must already exist and the output file must not exist. The default
is a 1280x720 silent H.264 MP4 at 24 fps. Explicit alternatives are 9:16 (720x1280)
and 1:1 (720x720). Choose the profile to match the plan; project records do not store
aspect ratio. The first version uses hard cuts and black padding rather than cropping,
strips all audio, subtitles, chapters and input metadata, and normalizes frame timestamps.
Input video stream durations must be within 0.25 seconds of the planned shot. Tiny
differences may be trimmed or padded by repeating the final frame. Each normalized shot
and final output are probed for frame count, frame rate, dimensions, duration and silence.
An exclusive same-filesystem hard link publishes the verified file. Filesystems without
hard links are unsupported. Partial intermediate files are removed on normal errors;
a process crash can leave a private temp directory requiring operator cleanup.

The CLI checks regular non-symlink inputs, fixed filenames, maximum 256 MiB per clip,
1 GiB total, 4096 pixels per input dimension, and a shared subprocess deadline (default
600 seconds). It forces the MP4/MOV demuxer for inputs with external track references
disabled and file-only protocols. Concat uses generated safe relative names, never a
user-supplied playlist. It is NOT a media sandbox: file checks cannot prevent local races,
codec vulnerabilities, excessive decoder resources or disk exhaustion. Do not expose it
to untrusted input; a production worker needs an isolated non-root runtime, network denial,
resource/disk limits, patched tools, trusted asset resolver and authorization. FFmpeg is
installed in the CI test environment, not the API Docker image. No OS dependency audit
or production encoder performance claims are made. Review codec licensing for distribution.

Tests create real short synthetic red/blue MP4s with audio and different dimensions/rates,
check output order by decoded pixels and verify duration and silent output. Also test missing
and symlink input, duration mismatch, invalid limits and refusal to overwrite. No AI/video
provider calls or credits are used. The next assembly phase needs authenticated artifact
retrieval, production worker integration and audio/transition composition.
