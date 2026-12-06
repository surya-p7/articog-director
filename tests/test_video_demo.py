import json
import shutil
import subprocess

import pytest

from director.evaluation.video_demo import run

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg and ffprobe required",
)


def pixel(path, seconds):
    result = subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-ss", str(seconds), "-i", str(path),
        "-vf", "scale=1:1", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ], check=True, stdout=subprocess.PIPE, timeout=30)
    return tuple(result.stdout)


def test_offline_demo_connects_plan_revision_and_real_media(tmp_path):
    root = tmp_path / "demo"
    report = run(root)
    assert report["mode"] == "offline_synthetic_video_demo"
    assert report["llm_provider"] == "fake"
    assert report["stored_jobs_still_blocked"]
    assert not report["live_dispatch"] and not report["ai_media_generated"]
    assert report["synthetic_clips_copied"] == 2 and report["synthetic_clips_replaced"] == 1
    assert report["source_preview"]["duration_seconds"] == report["revised_preview"]["duration_seconds"] == 18
    assert report["source_preview"]["audio"] and report["revised_preview"]["audio"]
    assert json.loads((root / "report.json").read_text()) == report
    old, new = root / "source-preview.mp4", root / "revised-preview.mp4"
    assert pixel(old, 2) == pixel(new, 2)
    assert pixel(old, 14) == pixel(new, 14)
    before, after = pixel(old, 8), pixel(new, 8)
    assert before[1] > before[0] + 50
    assert after[0] > before[0] + 100 and after[1] > 100
    with pytest.raises(FileExistsError):
        run(root)
    assert json.loads((root / "report.json").read_text()) == report
