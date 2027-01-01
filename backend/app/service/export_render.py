"""成片导出渲染管线（ticket 10）：ffmpeg 多选段拼接 + 居中裁切 9:16 + ASS/libass 字幕与科普提示语烧录。"""

import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from app.config import get_settings
from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import storage
from app.service.compliance import DISCLAIMER_TEXT
from app.service import drafts as draft_service

OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920
OUTPUT_FPS = 30
AUDIO_FADE_SECONDS = 0.02
DISCLAIMER_SECONDS = 3.0

# 字幕样式参数（与前端预览保持一致：底部居中、白字黑边、中文字体）
SUBTITLE_FONT_SIZE = 64
SUBTITLE_MARGIN_V = 180
SUBTITLE_OUTLINE = 4
DISCLAIMER_FONT_SIZE = 46


class ExportRenderError(Exception):
    """成片渲染失败。"""


def resolve_export_ffmpeg() -> str:
    settings = get_settings()
    if settings.export_ffmpeg_path:
        return settings.export_ffmpeg_path
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return settings.ffmpeg_path


def _ass_time(seconds: float) -> str:
    centis = max(0, int(round(seconds * 100)))
    hours, rem = divmod(centis, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def _wrap_ass_text(text: str, max_chars: int = 16) -> str:
    lines: list[str] = []
    current = ""
    for char in text:
        current += char
        if len(current) >= max_chars and char in "，。；、；,.; ":
            lines.append(current)
            current = ""
    if current:
        lines.append(current)
    return "\\N".join(_ass_escape(line) for line in lines)


def build_ass(draft: dict[str, Any], *, font_name: str | None = None) -> str:
    """按草稿字幕与科普提示语生成 ASS 字幕文件内容（1080×1920 坐标系）。"""
    settings = get_settings()
    font = font_name or settings.export_font_name
    total = float(draft["total_duration_seconds"])
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {OUTPUT_WIDTH}",
        f"PlayResY: {OUTPUT_HEIGHT}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        # 字幕：底部居中、白字黑边
        f"Style: Default,{font},{SUBTITLE_FONT_SIZE},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,{SUBTITLE_OUTLINE},1,2,60,60,{SUBTITLE_MARGIN_V},1",
        # 科普提示语：居中、半透明底、白字（BorderStyle=3 不透明底框由 OutlineColour 取色）
        f"Style: Disclaimer,{font},{DISCLAIMER_FONT_SIZE},&H00FFFFFF,&H00FFFFFF,&H66000000,&H66000000,"
        "-1,0,0,0,100,100,0,0,3,16,0,5,80,80,80,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for subtitle in draft.get("subtitles", []):
        start = float(subtitle["start_seconds"])
        end = float(subtitle["end_seconds"])
        if end <= start:
            continue
        lines.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{_ass_escape(subtitle['text'])}"
        )
    if draft.get("includes_disclaimer") and total > 0:
        disclaimer_start = max(0.0, total - DISCLAIMER_SECONDS)
        lines.append(
            f"Dialogue: 0,{_ass_time(disclaimer_start)},{_ass_time(total)},Disclaimer,,0,0,0,,"
            f"{_wrap_ass_text(DISCLAIMER_TEXT)}"
        )
    return "\n".join(lines) + "\n"


def _clip_working_files(clip_ids: list[str]) -> dict[str, Path]:
    """取草稿选段对应的素材版本（需要打码的素材即打码版工作副本，未打码素材为原版工作副本）。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, status, file_path FROM source_clips WHERE id = ANY(%s)", (clip_ids,)
        )
        rows = {str(row["id"]): row for row in cur.fetchall()}
    files: dict[str, Path] = {}
    for clip_id in clip_ids:
        row = rows.get(clip_id)
        if row is None or row["status"] != "ready" or not row["file_path"]:
            raise ExportRenderError(f"素材未就绪或工作副本不存在：{clip_id}")
        path = storage.resolve(row["file_path"])
        if not path.exists():
            raise ExportRenderError(f"素材工作副本文件不存在：{row['file_path']}")
        files[clip_id] = path
    return files


def render_export(
    draft_id,
    output_path: Path,
    *,
    progress_cb: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """按草稿渲染成片：1080×1920 / 30fps / H.264 + AAC 48kHz，烧录 ASS 字幕与科普提示语。"""
    settings = get_settings()
    draft = draft_service.get_draft(draft_id)
    segments = draft["segments"]
    if not segments:
        raise ExportRenderError("草稿没有选段，无法导出")

    clip_files = _clip_working_files(sorted({str(seg["clip_id"]) for seg in segments}))
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path = output_path.parent / "subs.ass"
    ass_path.write_text(build_ass(draft), encoding="utf-8")

    total_duration = sum(
        float(seg["source_end_seconds"]) - float(seg["source_start_seconds"])
        for seg in segments
    )
    if total_duration <= 0:
        raise ExportRenderError("草稿总时长为 0，无法导出")

    ffmpeg = resolve_export_ffmpeg()
    args: list[str] = [ffmpeg, "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]
    for segment in segments:
        start = float(segment["source_start_seconds"])
        duration = float(segment["source_end_seconds"]) - start
        args += ["-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(clip_files[str(segment["clip_id"])])]

    filters: list[str] = []
    for index, segment in enumerate(segments):
        duration = float(segment["source_end_seconds"]) - float(segment["source_start_seconds"])
        fade_duration = min(AUDIO_FADE_SECONDS, max(duration / 2.0, 0.005))
        fade_out_start = max(0.0, duration - fade_duration)
        filters.append(
            f"[{index}:v]scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={OUTPUT_WIDTH}:{OUTPUT_HEIGHT},setsar=1,fps={OUTPUT_FPS},format=yuv420p[v{index}]"
        )
        filters.append(
            f"[{index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"afade=t=in:st=0:d={fade_duration:.3f},"
            f"afade=t=out:st={fade_out_start:.3f}:d={fade_duration:.3f}[a{index}]"
        )
    concat_inputs = "".join(f"[v{index}][a{index}]" for index in range(len(segments)))
    filters.append(f"{concat_inputs}concat=n={len(segments)}:v=1:a=1[cv][ca]")
    ass_filter = "ass=filename=subs.ass"
    if settings.export_fonts_dir:
        ass_filter += f":fontsdir={settings.export_fonts_dir.replace(chr(92), '/')}"
    filters.append(f"[cv]{ass_filter}[vout]")

    args += [
        "-filter_complex", ";".join(filters),
        "-map", "[vout]",
        "-map", "[ca]",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-pix_fmt", "yuv420p",
        "-r", str(OUTPUT_FPS),
        "-c:a", "aac",
        "-ar", "48000",
        "-b:a", "128k",
        "-movflags", "+faststart",
        "-t", f"{total_duration:.3f}",
        str(output_path),
    ]

    stderr_path = output_path.parent / "ffmpeg_stderr.log"
    started = time.perf_counter()
    with stderr_path.open("wb") as stderr_file:
        proc = subprocess.Popen(
            args,
            cwd=str(output_path.parent),
            stdout=subprocess.PIPE,
            stderr=stderr_file,
        )
        last_logged = -1
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.decode("utf-8", errors="replace").strip()
            key, _, value = line.partition("=")
            if key in ("out_time_us", "out_time_ms") and value not in ("", "N/A"):
                try:
                    seconds = float(value) / 1_000_000.0
                except ValueError:
                    continue
                percent = min(99, max(0, int(seconds / total_duration * 100)))
                if progress_cb and percent >= last_logged + 5:
                    progress_cb(percent)
                    last_logged = percent
        returncode = proc.wait(timeout=settings.transcode_timeout_seconds)
    stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace").strip()
    stderr_path.unlink(missing_ok=True)

    if returncode != 0 or not output_path.exists():
        output_path.unlink(missing_ok=True)
        lines = [line for line in stderr_text.splitlines() if line.strip()]
        detail = lines[-1][-300:] if lines else "ffmpeg 渲染失败"
        raise ExportRenderError(f"成片渲染失败：{detail}")
    if progress_cb:
        progress_cb(100)
    return {
        "output_path": str(output_path),
        "total_duration_seconds": round(total_duration, 3),
        "segment_count": len(segments),
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }
