"""Assemble a local preview, optionally preserving shot audio, from trusted MP4 clips."""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from time import monotonic

from director.domain.projects import VideoProject

PROFILES = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (720, 720)}
FPS = 24
AUDIO_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_FRAME_BYTES = AUDIO_CHANNELS * 2
TOLERANCE_SECONDS = 0.25
MAX_CLIP_BYTES = 256 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_INPUT_DIMENSION = 4096


class AssemblyError(Exception):
    """Sanitized local assembly error."""


def _run(command: list[str], deadline: float) -> bytes:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise AssemblyError("Preview assembly deadline exceeded.")
    try:
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=remaining, check=True,
        )
        return result.stdout
    except subprocess.TimeoutExpired:
        raise AssemblyError("Preview assembly deadline exceeded.") from None
    except (OSError, subprocess.CalledProcessError):
        raise AssemblyError("Media tool failed; check local clip format and decoder support.") from None


def _probe(path: Path, deadline: float) -> dict:
    data = _run([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
        "-enable_drefs", "0", "-use_absolute_path", "0",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,duration,start_time,avg_frame_rate,nb_frames,sample_rate,channels:stream_disposition=attached_pic",
        "-of", "json", str(path),
    ], deadline)
    try:
        streams = json.loads(data)["streams"]
        video = [s for s in streams if s.get("codec_type") == "video"]
        if len(video) != 1 or video[0].get("disposition", {}).get("attached_pic"):
            raise ValueError("Expected one video stream")
        audio = [s for s in streams if s.get("codec_type") == "audio"]
        return video[0] | {"audio_streams": len(audio), "audio_details": audio}
    except (ValueError, TypeError, KeyError):
        raise AssemblyError("Expected a valid MP4 with one video stream.") from None


def _duration(stream: dict) -> float:
    try:
        value = float(stream["duration"])
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Invalid duration")
        return value
    except (KeyError, ValueError, TypeError):
        raise AssemblyError("Video stream has no usable duration.") from None


def _verify(path: Path, duration: int, size: tuple[int, int], deadline: float, *, audio: bool = False) -> None:
    stream = _probe(path, deadline)
    try:
        valid = (
            (stream["width"], stream["height"]) == size
            and stream["avg_frame_rate"] == "24/1"
            and int(stream["nb_frames"]) == duration * FPS
            and abs(_duration(stream) - duration) <= 1 / FPS
            and stream["audio_streams"] == int(audio)
        )
    except (KeyError, ValueError, TypeError):
        valid = False
    if not valid:
        raise AssemblyError("Normalized video does not match the requested timeline.")
    if audio:
        track = stream["audio_details"][0]
        try:
            valid_audio = (
                track["codec_name"] == "aac"
                and int(track["sample_rate"]) == AUDIO_RATE
                and track["channels"] == AUDIO_CHANNELS
                and abs(float(track["start_time"])) <= 1 / FPS
                and abs(_duration(track) - duration) <= 1 / FPS
            )
        except (KeyError, ValueError, TypeError):
            valid_audio = False
        if not valid_audio:
            raise AssemblyError("Output audio does not match the requested timeline.")


def _append_audio(source: Path, stream: dict, duration: int, work: Path, timeline: Path, deadline: float) -> bool:
    """Append exact-length signed 16-bit stereo PCM; preserve timestamp offsets."""
    try:
        start = float(stream["start_time"])
    except (KeyError, TypeError, ValueError):
        raise AssemblyError("Audio preservation requires a known zero-origin video timeline.") from None
    if not math.isfinite(start) or abs(start) > 0.000001:
        raise AssemblyError("Audio preservation requires a known zero-origin video timeline.")
    count = stream["audio_streams"]
    if count > 1:
        raise AssemblyError("Audio preservation requires at most one source audio track.")
    samples = duration * AUDIO_RATE
    expected_bytes = samples * AUDIO_FRAME_BYTES
    if count == 0:
        with timeline.open("ab") as target:
            # Bounded chunks rather than a duration-sized memory allocation.
            block = bytes(AUDIO_RATE * AUDIO_FRAME_BYTES)
            for _ in range(duration):
                target.write(block)
        return False
    segment = work / "shot_audio.pcm"
    filters = (
        f"aresample={AUDIO_RATE}:async=1:first_pts=0,"
        "aformat=sample_fmts=s16:channel_layouts=stereo,"
        f"apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB"
    )
    _run([
        "ffmpeg", "-v", "error", "-nostdin", "-copyts", "-protocol_whitelist", "file",
        "-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0", "-threads", "2",
        "-i", str(source), "-map", "0:a:0", "-vn", "-sn", "-dn", "-af", filters,
        "-c:a", "pcm_s16le", "-f", "s16le", str(segment),
    ], deadline)
    if segment.stat().st_size != expected_bytes:
        raise AssemblyError("Source audio could not be normalized to the planned duration.")
    with segment.open("rb") as src, timeline.open("ab") as target:
        shutil.copyfileobj(src, target)
    segment.unlink()
    return True


def assemble_preview(
    project: VideoProject, clips_dir: Path, output: Path, *, aspect_ratio: str = "16:9",
    timeout_s: float = 600, preserve_audio: bool = False,
) -> dict:
    """Local operator-only hard-cut preview. Source clips must be trusted files."""
    if aspect_ratio not in PROFILES or not math.isfinite(timeout_s) or not 1 <= timeout_s <= 1800:
        raise AssemblyError("Invalid preview profile or deadline.")
    # Revalidate even when a caller constructed or mutated a Pydantic object.
    project = VideoProject.model_validate(project.model_dump(mode="json"))
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise AssemblyError("Install FFmpeg and ffprobe before assembling a preview.")
    if not clips_dir.is_dir() or clips_dir.is_symlink():
        raise AssemblyError("Use an existing local clip directory.")
    root = clips_dir.resolve()
    if output.suffix.lower() != ".mp4" or output.exists() or output.is_symlink():
        raise AssemblyError("Output must be a new MP4 file.")
    if not output.parent.is_dir():
        raise AssemblyError("Output directory must exist.")
    destination = output.parent.resolve() / output.name
    deadline = monotonic() + timeout_s
    size = PROFILES[aspect_ratio]
    width, height = size
    inputs = []
    total_bytes = 0
    for shot in project.shots:
        path = root / f"shot_{shot.shot_index:03d}.mp4"
        if path.is_symlink() or not path.is_file():
            raise AssemblyError("Every planned shot requires a regular local MP4 file.")
        nbytes = path.stat().st_size
        total_bytes += nbytes
        if not 0 < nbytes <= MAX_CLIP_BYTES or total_bytes > MAX_TOTAL_BYTES:
            raise AssemblyError("Input clips exceed the local assembly byte limits.")
        inputs.append((shot, path))

    # Private temp directory on the output filesystem; publish only verified output.
    # No caller-supplied paths are interpolated into concat manifests or filter graphs.
    with tempfile.TemporaryDirectory(prefix=".director-preview-", dir=destination.parent) as tmp:
        work = Path(tmp)
        normalized = []
        audio_timeline = work / "timeline.pcm"
        audio_shots = 0
        for shot, source in inputs:
            stream = _probe(source, deadline)
            if (not 1 <= stream.get("width", 0) <= MAX_INPUT_DIMENSION
                    or not 1 <= stream.get("height", 0) <= MAX_INPUT_DIMENSION):
                raise AssemblyError("Input video dimensions exceed the preview limits.")
            duration = shot.duration_seconds
            if abs(_duration(stream) - duration) > TOLERANCE_SECONDS:
                raise AssemblyError("Source clip duration differs from the planned shot.")
            target = work / f"normalized_{shot.shot_index:03d}.mp4"
            filters = (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS},"
                f"tpad=stop_mode=clone:stop_duration={TOLERANCE_SECONDS},"
                f"trim=duration={duration},setpts=N/({FPS}*TB)"
            )
            _run([
                "ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file", "-f", "mov",
                "-enable_drefs", "0", "-use_absolute_path", "0", "-threads", "2", "-i", str(source),
                "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
                "-vf", filters, "-frames:v", str(duration * FPS), "-r", str(FPS),
                "-c:v", "libx264", "-threads", "2", "-preset", "fast", "-crf", "20", "-bf", "0",
                "-pix_fmt", "yuv420p", "-video_track_timescale", "24000", str(target),
            ], deadline)
            _verify(target, duration, size, deadline)
            normalized.append(target.name)
            if preserve_audio and _append_audio(source, stream, duration, work, audio_timeline, deadline):
                audio_shots += 1
        manifest = work / "concat.txt"
        manifest.write_text("".join(f"file '{name}'\n" for name in normalized), encoding="utf-8")
        final = work / "preview.mp4"
        command = [
            "ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file", "-f", "concat", "-safe", "1",
            "-i", str(manifest),
        ]
        if preserve_audio:
            if audio_timeline.stat().st_size != project.duration_seconds * AUDIO_RATE * AUDIO_FRAME_BYTES:
                raise AssemblyError("Combined audio does not match the project timeline.")
            command.extend([
                "-protocol_whitelist", "file", "-f", "s16le", "-ar", str(AUDIO_RATE),
                "-ac", str(AUDIO_CHANNELS), "-i", str(audio_timeline),
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            ])
        else:
            command.extend(["-map", "0:v:0", "-an", "-c", "copy"])
        command.extend(["-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", str(final)])
        _run(command, deadline)
        _verify(final, project.duration_seconds, size, deadline, audio=preserve_audio)
        # Same-filesystem hard link is exclusive; never replace an existing destination.
        try:
            os.link(final, destination)
        except OSError:
            raise AssemblyError("Could not publish preview without overwriting an existing file.") from None
    return {
        "mode": "local_av_preview" if preserve_audio else "local_silent_preview",
        "project_id": project.id, "shots": len(project.shots),
        "duration_seconds": project.duration_seconds, "width": width, "height": height,
        "fps": FPS, "audio": preserve_audio, "live_dispatch": False,
        "audio_sample_rate": AUDIO_RATE if preserve_audio else None,
        "audio_channels": AUDIO_CHANNELS if preserve_audio else None,
        "shots_with_source_audio": audio_shots,
        "shots_with_inserted_silence": len(project.shots) - audio_shots if preserve_audio else 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--clips-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--aspect-ratio", choices=PROFILES, default="16:9")
    parser.add_argument("--timeout-s", type=float, default=600)
    parser.add_argument("--preserve-audio", action="store_true", help="Include normalized shot audio and silence")
    args = parser.parse_args()
    try:
        project = VideoProject.model_validate_json(args.project.read_bytes())
        report = assemble_preview(project, args.clips_dir, args.output,
                                  aspect_ratio=args.aspect_ratio, timeout_s=args.timeout_s,
                                  preserve_audio=args.preserve_audio)
    except (AssemblyError, ValueError, OSError):
        parser.exit(1, "Preview assembly failed; check the local project, clips and output destination.\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
