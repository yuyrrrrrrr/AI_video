"""静音 / 气口检测（ticket 04）：动态响度阈值（auto-editor 风格自适应阈值，避免嘈杂环境固定阈值失效）。"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings


class SilenceDetectionError(Exception):
    """静音检测失败（无法解码音频等）。"""


@dataclass(frozen=True)
class SilenceInterval:
    start_seconds: float
    end_seconds: float


def _decode_pcm(source: Path, sample_rate: int):
    import numpy as np

    settings = get_settings()
    cmd = [
        settings.ffmpeg_path, "-v", "error", "-i", str(source),
        "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=settings.transcode_timeout_seconds)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SilenceDetectionError(f"音频解码失败：{exc}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise SilenceDetectionError(
            f"音频解码失败：{detail[-1][-300:] if detail else 'ffmpeg 错误'}"
        )
    if not proc.stdout:
        raise SilenceDetectionError("音轨为空，无法检测静音")
    return np.frombuffer(proc.stdout, dtype=np.int16).astype("float32") / 32768.0


def detect_silences(
    source: Path,
    *,
    min_silence_seconds: float | None = None,
    adaptive_ratio: float | None = None,
    frame_ms: int = 20,
    sample_rate: int = 16000,
) -> list[SilenceInterval]:
    """按自适应响度阈值检测静音区间。

    threshold = p10(帧响度 dB) + adaptive_ratio * (p85 - p10)；低于阈值且持续
    >= min_silence_seconds 的连续帧作为静音 / 气口区间。响度几乎恒定的音频（全静音 /
    全有声）返回空列表，不会把整段判成静音。
    """
    import numpy as np

    settings = get_settings()
    min_silence = (
        settings.silence_min_duration_seconds
        if min_silence_seconds is None
        else min_silence_seconds
    )
    ratio = settings.silence_adaptive_ratio if adaptive_ratio is None else adaptive_ratio

    samples = _decode_pcm(Path(source), sample_rate)
    frame_len = max(1, int(sample_rate * frame_ms / 1000))
    frame_count = len(samples) // frame_len
    if frame_count == 0:
        return []

    frames = samples[: frame_count * frame_len].reshape(frame_count, frame_len)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    db = 20.0 * np.log10(np.maximum(rms, 1e-6))

    noise_floor = float(np.percentile(db, 10))
    loud_level = float(np.percentile(db, 85))
    dynamic_range = loud_level - noise_floor
    if dynamic_range < 3.0:
        return []

    threshold = noise_floor + ratio * dynamic_range
    is_silent = db < threshold

    frame_seconds = frame_len / sample_rate
    runs: list[tuple[float, float]] = []
    run_start: int | None = None
    for index, silent in enumerate(is_silent):
        if silent and run_start is None:
            run_start = index
        elif not silent and run_start is not None:
            runs.append((run_start * frame_seconds, index * frame_seconds))
            run_start = None
    if run_start is not None:
        runs.append((run_start * frame_seconds, frame_count * frame_seconds))

    merged: list[tuple[float, float]] = []
    for start, end in runs:
        if merged and start - merged[-1][1] < 0.1:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))

    return [
        SilenceInterval(start_seconds=round(start, 3), end_seconds=round(end, 3))
        for start, end in merged
        if end - start >= min_silence
    ]
