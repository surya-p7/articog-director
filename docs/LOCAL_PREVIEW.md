# Local video preview (PR 23 and PR 26)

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
aspect ratio. The default uses hard cuts and black padding rather than cropping,
strips all audio, subtitles, chapters and input metadata, and normalizes frame timestamps.
Use the optional audio mode described below to retain source shot audio.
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


## Optional audiovisual preview (PR 26)

    python -m director.media.assembly --project project.json --clips-dir ./clips --output ./av-preview.mp4 --aspect-ratio 16:9 --preserve-audio

The default is unchanged: silent H.264 video. The explicit preserve-audio mode
normalizes the single source audio track to 48 kHz stereo signed 16-bit PCM per
shot, retaining timestamp offsets relative to a zero-origin video stream. Clips
without audio contribute exact-duration silence. Short audio is padded with
silence and long audio is trimmed at the planned shot boundary. Nonzero or
unknown video start timestamps and multiple audio tracks are rejected in this
mode rather than guessing track selection or alignment.

The exact sample counts are checked before concatenation. The whole PCM timeline
is encoded to AAC once at 192 kbps and muxed with the normalized video, avoiding
separate AAC encoder priming at each cut. The final video checks remain in force;
the audio codec, channels, rate, start time and duration are also checked (one
video-frame tolerance for audio container timing). This is timeline normalization,
not a perceptual lip-sync guarantee. AAC decoding may include a few padding
samples. Reports distinguish audio-bearing shots and inserted-silence shots;
an all-silent source project still has a silent AAC track when explicitly enabled.

Shot-audio preservation alone does not perform loudness normalization, music/voiceover generation,
ducking, mixing, crossfade or audio enhancement. Optional local mixing is described below. Channel conversion and resampling may change
signal levels. Choose preserve-audio only when the intended video should have
audio; VideoProject does not record the original plan's generate_audio setting.
The trust boundary, local-only input requirements and resource caveats above
remain unchanged. Tests decode real synthetic MP4 audio and check sound/silence
at shot boundaries, delayed/short audio, entirely silent sources and ambiguous
track rejection. No live generation or production storage is involved.


## Optional music and narration mix (PR 27)

    python -m director.media.assembly --project project.json --clips-dir ./clips --output ./mixed.mp4 --preserve-audio --music ./music.wav --narration ./voice.wav --shot-gain 0.5 --music-gain 0.25 --narration-gain 1 --music-fade-in 0.5 --music-fade-out 0.5 --duck-music

Music and narration are optional trusted local WAV files (regular non-symlink,
maximum 64 MiB each). Use only rights-cleared audio. Both start at project time
zero, are resampled to 48 kHz stereo PCM, and are trimmed or silence-padded to the
timeline. No looping, offset editing, music search or speech synthesis. Without
--preserve-audio, shot audio is omitted even when music/narration is present.
All gains are linear amplitude multipliers in [0,1], not decibels; defaults are
shot 1, music 0.25, narration 1. Music fades are measured in seconds relative
to the full project timeline, not the shorter source track's end. Their combined
duration may not exceed the project runtime.

Optional ducking attenuates music according to the post-gain narration RMS in
20 ms PCM blocks, with a fixed threshold, ratio, attack and release and
interpolated per-frame gain. During silence the envelope recovers toward unity.
PR 28 replaces the FFmpeg sidechain graph after CI found music missing after
narration ended; the original decoded-output regression remains required. It requires both tracks and
positive narration gain. It is not speech detection and does not duck shot audio.
Tracks are summed without automatic gain normalization, with a lookahead limiter
and delay compensation before the single AAC encode. The limiter is not LUFS
normalization or a true-peak guarantee. Sample counts and final stream checks
remain mandatory. The old silent and shot-audio-only commands remain unchanged.
The report records mix controls without copying source paths.

Tests use original synthetic tones, decode the output, check distinct frequency
components, verify ducking and silence, and reject invalid controls and symlinks.
The existing local-only trust boundary applies; no customer uploads, live
generation, TTS, remote media or artifact storage is introduced.
