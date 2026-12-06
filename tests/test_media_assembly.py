import shutil
import subprocess

import pytest

from director.domain.projects import ProjectShot, VideoProject
from director.media.assembly import AssemblyError, assemble_preview

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg and ffprobe required",
)


@pytest.fixture
def project():
    return VideoProject(plan_id="plan_preview", duration_seconds=2, shots=[
        ProjectShot(shot_index=i, scene_index=1, duration_seconds=1, model_id="seedance-2.0")
        for i in (1, 2)
    ])


def clip(path, color, *, size="320x240", rate=30, duration=1):
    subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi",
        "-i", f"color=c={color}:s={size}:r={rate}:d={duration}",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
        "-t", str(duration), "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(path),
    ], check=True, timeout=30)


def pixel(path, seconds):
    result = subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-ss", str(seconds), "-i", str(path),
        "-vf", "scale=1:1", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ], check=True, stdout=subprocess.PIPE, timeout=30)
    return tuple(result.stdout)


def test_real_mp4_preview_order_duration_and_no_audio(tmp_path, project):
    clip(tmp_path / "shot_001.mp4", "red")
    clip(tmp_path / "shot_002.mp4", "blue", size="640x360", rate=25)
    output = tmp_path / "preview.mp4"
    report = assemble_preview(project, tmp_path, output, aspect_ratio="16:9", timeout_s=90)
    assert output.is_file()
    assert report["duration_seconds"] == 2
    assert report["fps"] == 24 and report["width"] == 1280 and report["height"] == 720
    assert not report["audio"] and not report["live_dispatch"]
    first, second = pixel(output, 0.25), pixel(output, 1.25)
    assert first[0] > first[2] + 50
    assert second[2] > second[0] + 50
    original = output.read_bytes()
    with pytest.raises(AssemblyError, match="new MP4"):
        assemble_preview(project, tmp_path, output)
    assert output.read_bytes() == original
    assert not list(tmp_path.glob(".director-preview-*"))


def test_missing_or_symlink_clip_rejected(tmp_path, project):
    output = tmp_path / "preview.mp4"
    with pytest.raises(AssemblyError, match="Every planned shot"):
        assemble_preview(project, tmp_path, output)
    source = tmp_path / "source.mp4"
    clip(source, "red")
    (tmp_path / "shot_001.mp4").symlink_to(source)
    with pytest.raises(AssemblyError, match="Every planned shot"):
        assemble_preview(project, tmp_path, output)
    assert not output.exists()


def test_duration_mismatch_leaves_no_output(tmp_path, project):
    clip(tmp_path / "shot_001.mp4", "red", duration=2)
    clip(tmp_path / "shot_002.mp4", "blue")
    output = tmp_path / "preview.mp4"
    with pytest.raises(AssemblyError, match="duration"):
        assemble_preview(project, tmp_path, output)
    assert not output.exists()
    assert not list(tmp_path.glob(".director-preview-*"))


def test_invalid_profile_and_deadline(tmp_path, project):
    for kwargs in ({"aspect_ratio": "4:3"}, {"timeout_s": 0}):
        with pytest.raises(AssemblyError, match="profile or deadline"):
            assemble_preview(project, tmp_path, tmp_path / "preview.mp4", **kwargs)
