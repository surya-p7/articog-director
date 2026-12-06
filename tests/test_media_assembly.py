import array
import math
import shutil
import subprocess
import wave
from time import monotonic

import pytest

from director.domain.projects import ProjectShot, VideoProject
from director.media.assembly import AssemblyError, AudioMix, _duck_pcm, assemble_preview

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg and ffprobe required",
)


@pytest.fixture
def project():
    return VideoProject(plan_id="plan_preview", duration_seconds=2, shots=[
        ProjectShot(shot_index=i, scene_index=1, duration_seconds=1, model_id="seedance-2.0")
        for i in (1, 2)
    ])


def clip(path, color, *, size="320x240", rate=30, duration=1,
         audio=True, delay=0, audio_duration=None, sample_rate=44100, tracks=1):
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi",
        "-i", f"color=c={color}:s={size}:r={rate}:d={duration}",
    ]
    if audio:
        command.extend([
            "-itsoffset", str(delay), "-f", "lavfi", "-i",
            f"sine=frequency=440:sample_rate={sample_rate}:duration={audio_duration or duration}",
            "-map", "0:v:0",
        ])
        for _ in range(tracks):
            command.extend(["-map", "1:a:0"])
        command.extend(["-c:a", "aac"])
    command.extend([
        "-t", str(duration), "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", str(path),
    ])
    subprocess.run(command, check=True, timeout=30)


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


def audio_samples(path):
    result = subprocess.run([
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(path),
        "-map", "0:a:0", "-f", "s16le", "-c:a", "pcm_s16le", "-",
    ], check=True, stdout=subprocess.PIPE, timeout=30)
    samples = array.array("h")
    samples.frombytes(result.stdout)
    return samples


def rms(samples, start, end):
    window = samples[int(start * 96000):int(end * 96000)]
    assert window
    return math.sqrt(sum(value * value for value in window) / len(window))


def test_audio_preserved_and_silence_inserted_at_correct_shot(tmp_path, project):
    clip(tmp_path / "shot_001.mp4", "red", audio=False)
    clip(tmp_path / "shot_002.mp4", "blue", sample_rate=32000, rate=25)
    output = tmp_path / "av.mp4"
    report = assemble_preview(project, tmp_path, output, preserve_audio=True, timeout_s=90)
    assert report["mode"] == "local_av_preview"
    assert report["audio"] and report["audio_sample_rate"] == 48000 and report["audio_channels"] == 2
    assert report["shots_with_source_audio"] == report["shots_with_inserted_silence"] == 1
    samples = audio_samples(output)
    assert rms(samples, 0.2, 0.8) < 20
    assert rms(samples, 1.2, 1.8) > 500
    assert abs(len(samples) / 96000 - 2) < 0.05
    first, second = pixel(output, 0.25), pixel(output, 1.25)
    assert first[0] > first[2] + 50 and second[2] > second[0] + 50


def test_delayed_short_audio_preserves_offset_and_pads_tail(tmp_path, project):
    clip(tmp_path / "shot_001.mp4", "red", delay=0.25, audio_duration=0.5)
    clip(tmp_path / "shot_002.mp4", "blue", audio=False)
    output = tmp_path / "av.mp4"
    assemble_preview(project, tmp_path, output, preserve_audio=True, timeout_s=90)
    samples = audio_samples(output)
    assert rms(samples, 0.02, 0.12) < 20
    assert rms(samples, 0.35, 0.55) > 500
    assert rms(samples, 0.85, 0.95) < 20
    assert rms(samples, 1.2, 1.8) < 20


def test_all_silent_sources_produce_silent_aac_track(tmp_path, project):
    clip(tmp_path / "shot_001.mp4", "red", audio=False)
    clip(tmp_path / "shot_002.mp4", "blue", audio=False)
    output = tmp_path / "av.mp4"
    report = assemble_preview(project, tmp_path, output, preserve_audio=True, timeout_s=90)
    assert report["shots_with_source_audio"] == 0
    assert report["shots_with_inserted_silence"] == 2
    assert rms(audio_samples(output), 0.1, 1.9) < 20


def test_ambiguous_audio_tracks_fail_without_publishing(tmp_path, project):
    clip(tmp_path / "shot_001.mp4", "red", tracks=2)
    clip(tmp_path / "shot_002.mp4", "blue")
    output = tmp_path / "av.mp4"
    with pytest.raises(AssemblyError, match="at most one"):
        assemble_preview(project, tmp_path, output, preserve_audio=True, timeout_s=90)
    assert not output.exists()
    assert not list(tmp_path.glob(".director-preview-*"))


def wav_tone(path, frequency, *, duration=2, amplitude=8000, rate=24000):
    samples = array.array("h", (
        int(amplitude * math.sin(2 * math.pi * frequency * i / rate))
        for i in range(int(duration * rate))
    ))
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(samples.tobytes())


def tone_level(samples, frequency, start, end):
    values = samples[int(start * 96000):int(end * 96000):2]
    real = sum(v * math.cos(2 * math.pi * frequency * i / 48000) for i, v in enumerate(values))
    imag = sum(v * math.sin(2 * math.pi * frequency * i / 48000) for i, v in enumerate(values))
    return 2 * math.hypot(real, imag) / len(values)


def test_mix_wav_music_narration_and_ducking(tmp_path, project):
    clip(tmp_path / "shot_001.mp4", "red", audio=False)
    clip(tmp_path / "shot_002.mp4", "blue", audio=False)
    music, voice = tmp_path / "music.wav", tmp_path / "voice.wav"
    wav_tone(music, 220)
    wav_tone(voice, 880, duration=1)
    output = tmp_path / "mixed.mp4"
    report = assemble_preview(project, tmp_path, output, timeout_s=90, audio_mix=AudioMix(
        music=music, narration=voice, music_gain=0.5, duck_music=True,
        music_fade_in=0.1, music_fade_out=0.1,
    ))
    assert report["audio"] and report["mix"]["duck_music"]
    assert report["shots_with_source_audio"] == 0
    samples = audio_samples(output)
    assert tone_level(samples, 880, 0.3, 0.7) > 3000
    assert tone_level(samples, 880, 1.4, 1.8) < 100
    before = tone_level(samples, 220, 0.4, 0.8)
    after = tone_level(samples, 220, 1.5, 1.8)
    assert after > 1000 and before < after * 0.7
    assert abs(len(samples) / 96000 - 2) < 0.05


def test_mix_shot_audio_gain_and_short_music_padding(tmp_path, project):
    clip(tmp_path / "shot_001.mp4", "red")
    clip(tmp_path / "shot_002.mp4", "blue")
    music = tmp_path / "music.wav"
    wav_tone(music, 220, duration=0.5)
    output = tmp_path / "mixed.mp4"
    assemble_preview(project, tmp_path, output, preserve_audio=True, timeout_s=90, audio_mix=AudioMix(
        music=music, shot_gain=0, music_gain=0.5,
    ))
    samples = audio_samples(output)
    assert tone_level(samples, 220, 0.1, 0.4) > 1000
    assert tone_level(samples, 440, 0.1, 0.4) < 100
    assert rms(samples, 1.2, 1.8) < 20


@pytest.mark.parametrize("mix, message", [
    (AudioMix(shot_gain=1.5), "gains"),
    (AudioMix(music_fade_in=3), "fades exceed"),
    (AudioMix(duck_music=True), "require a music track"),
    (AudioMix(), "at least one track"),
])
def test_invalid_mix_options_fail_before_media_processing(tmp_path, project, mix, message):
    with pytest.raises(AssemblyError, match=message):
        assemble_preview(project, tmp_path, tmp_path / "out.mp4", audio_mix=mix)


def test_untrusted_track_path_rejected(tmp_path, project):
    real = tmp_path / "real.wav"
    wav_tone(real, 220)
    link = tmp_path / "linked.wav"
    link.symlink_to(real)
    with pytest.raises(AssemblyError, match="regular local WAV"):
        assemble_preview(project, tmp_path, tmp_path / "out.mp4", audio_mix=AudioMix(music=link))


def test_pcm_ducking_recovers_after_silence(tmp_path):
    music, voice, out = (tmp_path / name for name in ("music.pcm", "voice.pcm", "out.pcm"))
    # Three seconds: silence, audible narration, silence. Use constant amplitude
    # to test the envelope directly, independently of FFmpeg and AAC.
    music.write_bytes(b"\x10\x27" * 96000 * 3)
    voice.write_bytes(bytes(192000) + b"\x10\x27" * 96000 + bytes(192000))
    _duck_pcm(music, voice, out, 1.0, monotonic() + 15)
    assert out.stat().st_size == music.stat().st_size
    samples = array.array("h")
    samples.frombytes(out.read_bytes())
    assert rms(samples, 0.2, 0.8) == 10000
    assert rms(samples, 1.2, 1.8) < 3000
    assert rms(samples, 2.7, 2.9) > 9800


def test_pcm_ducking_rejects_inconsistent_tracks(tmp_path):
    music, voice, out = (tmp_path / name for name in ("music.pcm", "voice.pcm", "out.pcm"))
    music.write_bytes(bytes(192000))
    voice.write_bytes(bytes(4))
    with pytest.raises(AssemblyError, match="inconsistent sample counts"):
        _duck_pcm(music, voice, out, 1.0, monotonic() + 15)
