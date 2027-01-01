import hashlib
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from app.service.asr import AsrError, AsrSegment, extract_asr_audio, get_asr_adapter
from app.service.keyframes import extract_keyframes
from app.service.shots import Shot, detect_shots
from app.service.silence import SilenceInterval, detect_silences
from app.service.subtitles import SubtitleLine, build_subtitle_lines


# ── 字幕断句规则 ──


def test_short_clean_segment_becomes_single_line():
    lines = build_subtitle_lines([AsrSegment(0.0, 1.5, "欢迎来到中医养生馆")])
    assert lines == [SubtitleLine(start_seconds=0.0, end_seconds=1.5, text="欢迎来到中医养生馆")]


def test_long_segment_splits_at_punctuation_with_line_limits():
    text = "今天给大家介绍艾灸的好处，艾灸可以温经散寒，特别适合秋冬季节。"
    lines = build_subtitle_lines([AsrSegment(0.0, 9.0, text)])
    assert len(lines) >= 2
    joined = "".join(line.text for line in lines)
    assert joined == text
    for line in lines:
        assert len(line.text) <= 16
        assert line.end_seconds - line.start_seconds <= 6.0 + 1e-6
    # 非末行尽量在标点处断句
    for line in lines[:-1]:
        assert line.text[-1] in "，,。.；;！!？?、：:"
    assert lines[0].start_seconds == 0.0
    assert lines[-1].end_seconds == pytest.approx(9.0)
    # 时间轴连续且递增
    for prev, nxt in zip(lines, lines[1:]):
        assert nxt.start_seconds == pytest.approx(prev.end_seconds)


def test_short_line_merges_when_gap_is_small_and_fragments_are_dropped():
    lines = build_subtitle_lines(
        [
            AsrSegment(0.0, 0.5, "你好"),
            AsrSegment(0.6, 1.8, "欢迎光临"),
            AsrSegment(3.0, 3.1, "嗯"),  # <0.2 秒碎片，丢弃
        ]
    )
    assert len(lines) == 1
    assert lines[0].text == "你好欢迎光临"
    assert lines[0].start_seconds == 0.0
    assert lines[0].end_seconds == 1.8


def test_pause_break_keeps_separate_lines_and_long_duration_is_split():
    paused = build_subtitle_lines(
        [
            AsrSegment(0.0, 1.5, "第一句话"),
            AsrSegment(2.0, 3.5, "第二句话"),
        ]
    )
    assert [line.text for line in paused] == ["第一句话", "第二句话"]

    long_segment = build_subtitle_lines([AsrSegment(0.0, 12.0, "一二三四五六七八九十")])
    assert len(long_segment) >= 2
    assert "".join(line.text for line in long_segment) == "一二三四五六七八九十"
    for line in long_segment:
        assert line.end_seconds - line.start_seconds <= 6.0 + 1e-6


# ── ASR 音频预处理 ──


def test_extract_asr_audio_denoises_to_16k_mono_wav(tmp_path, sample_videos, probe_json):
    source = sample_videos["portrait_20s.mp4"]()
    wav = extract_asr_audio(source, tmp_path / "asr.wav")
    assert wav.exists() and wav.stat().st_size > 1000
    stream = probe_json(wav)["streams"][0]
    assert stream["codec_name"] == "pcm_s16le"
    assert int(stream["sample_rate"]) == 16000
    assert int(stream["channels"]) == 1


def test_unknown_asr_backend_is_rejected():
    with pytest.raises(AsrError):
        get_asr_adapter("no_such_backend")


# ── 镜头切分 ──


def _ffmpeg(ffmpeg_tools, args: list[str]) -> None:
    ffmpeg, _ = ffmpeg_tools
    proc = subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr[-500:]


def test_detect_shots_finds_hard_cut_and_single_shot(tmp_path, ffmpeg_tools):
    two_shots = tmp_path / "two_shots.mp4"
    _ffmpeg(
        ffmpeg_tools,
        [
            "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=3",
            "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=10:d=3",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(two_shots),
        ],
    )
    shots = detect_shots(two_shots)
    assert len(shots) == 2
    assert shots[0].start_seconds == pytest.approx(0.0, abs=0.2)
    assert shots[0].end_seconds == pytest.approx(3.0, abs=0.5)
    assert shots[1].start_seconds == pytest.approx(shots[0].end_seconds, abs=0.01)
    assert shots[1].end_seconds == pytest.approx(6.0, abs=0.5)

    uniform = tmp_path / "uniform.mp4"
    _ffmpeg(
        ffmpeg_tools,
        [
            "-f", "lavfi", "-i", "color=c=green:s=160x90:r=10:d=3",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(uniform),
        ],
    )
    single = detect_shots(uniform)
    assert len(single) == 1
    assert single[0].start_seconds == 0.0
    assert single[0].end_seconds == pytest.approx(3.0, abs=0.3)


# ── 静音 / 气口检测 ──


def _write_wav(path: Path, segments: list[tuple[str, float, float]], sample_rate: int = 16000) -> Path:
    rng = np.random.default_rng(42)
    parts = []
    for kind, duration, amplitude in segments:
        count = int(sample_rate * duration)
        if kind == "sine":
            t = np.arange(count) / sample_rate
            parts.append(amplitude * np.sin(2 * np.pi * 440 * t))
        else:  # 底噪：非数字静音
            parts.append(amplitude * rng.uniform(-1.0, 1.0, count))
    data = (np.clip(np.concatenate(parts), -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as fp:
        fp.setnchannels(1)
        fp.setsampwidth(2)
        fp.setframerate(sample_rate)
        fp.writeframes(data.tobytes())
    return path


def test_adaptive_silence_detection_works_in_noisy_environment(tmp_path):
    noisy = _write_wav(
        tmp_path / "noisy.wav",
        [
            ("sine", 2.0, 0.6),
            ("noise", 2.0, 0.06),  # 底噪约 -29 dB，固定 -35dB 阈值会失效
            ("sine", 2.0, 0.6),
            ("noise", 1.0, 0.06),
        ],
    )
    silences = detect_silences(noisy)
    assert len(silences) == 2
    first, second = silences
    assert first.start_seconds == pytest.approx(2.0, abs=0.15)
    assert first.end_seconds == pytest.approx(4.0, abs=0.15)
    assert second.start_seconds == pytest.approx(6.0, abs=0.15)
    assert second.end_seconds == pytest.approx(7.0, abs=0.15)
    total_silence = sum(s.end_seconds - s.start_seconds for s in silences)
    assert total_silence < 0.6 * 7.0, "不应把整段判成静音"


def test_constant_loudness_audio_has_no_silence_intervals(tmp_path):
    loud_only = _write_wav(tmp_path / "loud.wav", [("sine", 4.0, 0.6)])
    assert detect_silences(loud_only) == []
    noise_only = _write_wav(tmp_path / "noise_only.wav", [("noise", 4.0, 0.1)])
    assert detect_silences(noise_only) == []


# ── 关键帧抽取 ──


def test_extract_keyframes_follows_shots_limits_size_and_returns_hashes(tmp_path, ffmpeg_tools):
    import cv2

    video = tmp_path / "big.mp4"
    _ffmpeg(
        ffmpeg_tools,
        [
            "-f", "lavfi", "-i", "color=c=red:s=640x360:r=10:d=2",
            "-f", "lavfi", "-i", "color=c=blue:s=640x360:r=10:d=2",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(video),
        ],
    )
    shots = detect_shots(video)
    out_dir = tmp_path / "keyframes"
    keyframes = extract_keyframes(video, shots, out_dir, max_frames=4)

    assert 2 <= len(keyframes) <= 4
    assert {k.shot_index for k in keyframes} == {0, 1}
    for keyframe in keyframes:
        path = Path(keyframe.file_path)
        assert path.exists() and path.suffix == ".jpg"
        data = path.read_bytes()
        assert data[:2] == b"\xff\xd8", "应为 JPEG"
        assert hashlib.sha256(data).hexdigest() == keyframe.sha256
        image = cv2.imread(str(path))
        assert max(image.shape[:2]) <= 512
        assert not hasattr(keyframe, "base64") and not hasattr(keyframe, "data")

    # 镜头多于名额时每镜头只取 1 帧
    many_shots = [Shot(index=i, start_seconds=i, end_seconds=i + 1) for i in range(5)]
    limited = extract_keyframes(video, many_shots, tmp_path / "limited", max_frames=3)
    assert len(limited) == 3
