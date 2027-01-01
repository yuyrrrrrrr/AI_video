"""ffprobe / ffmpeg 媒体处理封装（真实命令行子进程）。"""

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings


class MediaError(Exception):
    """媒体处理失败基类。"""


class MediaProbeError(MediaError):
    """ffprobe 无法解析文件。"""


class MediaTranscodeError(MediaError):
    """ffmpeg 转码失败。"""


@dataclass(frozen=True)
class MediaInfo:
    duration_seconds: float
    width: int  # 已按 rotation 元数据归一化为显示宽高
    height: int
    rotation_degrees: int  # 归一化到 0 / 90 / 180 / 270
    has_audio: bool


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _extract_rotation(video_stream: dict) -> int:
    for side_data in video_stream.get("side_data_list") or []:
        if "rotation" in side_data:
            try:
                return int(round(float(side_data["rotation"]))) % 360
            except (TypeError, ValueError):
                pass
    tags = video_stream.get("tags") or {}
    if tags.get("rotate") is not None:
        try:
            return int(round(float(tags["rotate"]))) % 360
        except (TypeError, ValueError):
            pass
    return 0


def probe_media(path: str | Path) -> MediaInfo:
    """用 ffprobe 读取时长、显示宽高（rotation 归一化）、旋转角度与是否有音频流。"""
    ffprobe = get_settings().ffprobe_path
    cmd = [
        ffprobe,
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = _run(cmd, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaProbeError(f"ffprobe 执行失败：{exc}") from exc
    if proc.returncode != 0:
        raise MediaProbeError((proc.stderr or "").strip()[-300:] or "ffprobe 解析失败")

    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaProbeError("ffprobe 输出不是合法 JSON") from exc

    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise MediaProbeError("文件中没有视频流")

    try:
        duration = float((data.get("format") or {}).get("duration") or video.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0

    rotation = _extract_rotation(video)
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    if rotation in (90, 270):
        width, height = height, width

    return MediaInfo(
        duration_seconds=round(duration, 3),
        width=width,
        height=height,
        rotation_degrees=rotation,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
    )


def transcode_to_working_copy(source: Path, target: Path, *, has_audio: bool) -> None:
    """生成 H.264 / AAC 工作副本（mp4，ffmpeg 默认自动按 rotation 摆正画面）。

    源没有音频流时补一条静音 AAC 音轨，保证工作副本始终是 H.264 + AAC。
    """
    settings = get_settings()
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = [settings.ffmpeg_path, "-y", "-loglevel", "error", "-i", str(source)]
    if has_audio:
        cmd += ["-map", "0:v:0", "-map", "0:a:0"]
    else:
        cmd += [
            "-f", "lavfi",
            "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-shortest",
        ]
    cmd += [
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-ar", "48000",
        "-movflags", "+faststart",
        str(target),
    ]
    try:
        proc = _run(cmd, timeout=settings.transcode_timeout_seconds)
    except (OSError, subprocess.TimeoutExpired) as exc:
        target.unlink(missing_ok=True)
        raise MediaTranscodeError(f"ffmpeg 执行失败：{exc}") from exc
    if proc.returncode != 0:
        target.unlink(missing_ok=True)
        detail = (proc.stderr or "").strip().splitlines()
        raise MediaTranscodeError(detail[-1][-300:] if detail else "ffmpeg 转码失败")
