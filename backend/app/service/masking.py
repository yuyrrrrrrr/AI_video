"""肖像打码：采样检测 + 跨帧跟踪 + 框外扩与马赛克合成（ticket 03）。

策略：
1. 按 sample_interval 采样帧做人脸检测，跨采样帧按 IoU 关联成轨迹，轨迹内线性插值得到每帧框；
   轨迹覆盖帧数占比 >= track_confidence_threshold 时直接使用插值框。
2. 否则回退逐帧检测（相邻帧框做简单平滑），逐帧人脸覆盖占比 >= min_face_coverage 才算成功。
3. 每帧框按 box_expand 外扩后做马赛克；原始帧经 ffmpeg 管道重编码为 H.264，音频从工作副本直接复制。
"""

import math
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.config import get_settings
from app.service.face_detection import FaceBox, FaceDetector, FaceDetectorError


class MaskingError(Exception):
    """打码失败（检测覆盖率不足 / 检测器异常 / 编码失败）。"""


@dataclass(frozen=True)
class MaskResult:
    frames: int
    coverage: float
    used_fallback: bool
    track_count: int
    fps: float


def _iou(a: FaceBox, b: FaceBox) -> float:
    inter_w = max(0.0, min(a.x + a.width, b.x + b.width) - max(a.x, b.x))
    inter_h = max(0.0, min(a.y + a.height, b.y + b.height) - max(a.y, b.y))
    inter = inter_w * inter_h
    if inter <= 0:
        return 0.0
    union = a.width * a.height + b.width * b.height - inter
    return inter / union if union > 0 else 0.0


def _interpolate(a: FaceBox, b: FaceBox, t: float) -> FaceBox:
    return FaceBox(
        x=a.x + (b.x - a.x) * t,
        y=a.y + (b.y - a.y) * t,
        width=a.width + (b.width - a.width) * t,
        height=a.height + (b.height - a.height) * t,
        confidence=min(a.confidence, b.confidence),
    )


def _detect(detector: FaceDetector, frame, frame_index: int) -> list[FaceBox]:
    try:
        return list(detector.detect(frame, frame_index))
    except MaskingError:
        raise
    except FaceDetectorError as exc:
        raise MaskingError(f"人脸检测失败：{exc}") from exc
    except Exception as exc:
        raise MaskingError(f"人脸检测失败：{exc}") from exc


def _build_tracks(sampled: dict[int, list[FaceBox]]) -> list[list[tuple[int, FaceBox]]]:
    tracks: list[list[tuple[int, FaceBox]]] = []
    active: list[int] = []
    for frame_index in sorted(sampled):
        used: set[int] = set()
        next_active: list[int] = []
        for det in sampled[frame_index]:
            best_track: int | None = None
            best_iou = 0.2
            for track_index in active:
                if track_index in used:
                    continue
                iou = _iou(det, tracks[track_index][-1][1])
                if iou > best_iou:
                    best_iou = iou
                    best_track = track_index
            if best_track is not None:
                tracks[best_track].append((frame_index, det))
                used.add(best_track)
                next_active.append(best_track)
            else:
                tracks.append([(frame_index, det)])
                next_active.append(len(tracks) - 1)
        active = next_active
    return tracks


def _track_covered_frames(
    tracks: list[list[tuple[int, FaceBox]]], total_frames: int, sample_interval: int
) -> set[int]:
    covered: set[int] = set()
    for track in tracks:
        for i, (start, _box) in enumerate(track):
            if i + 1 < len(track):
                end = track[i + 1][0]
            else:
                end = min(start + sample_interval, total_frames)
            covered.update(range(start, end))
    return covered


def _boxes_from_tracks(
    tracks: list[list[tuple[int, FaceBox]]], total_frames: int, sample_interval: int
) -> dict[int, list[FaceBox]]:
    boxes: dict[int, list[FaceBox]] = {}
    for track in tracks:
        for i, (start, box) in enumerate(track):
            if i + 1 < len(track):
                end, end_box = track[i + 1]
                span = end - start
                for frame_index in range(start, end):
                    t = (frame_index - start) / span if span else 0.0
                    boxes.setdefault(frame_index, []).append(_interpolate(box, end_box, t))
            else:
                for frame_index in range(start, min(start + sample_interval, total_frames)):
                    boxes.setdefault(frame_index, []).append(box)
    return boxes


def _smooth_boxes(previous: list[FaceBox], current: list[FaceBox]) -> list[FaceBox]:
    smoothed: list[FaceBox] = []
    for det in current:
        best: FaceBox | None = None
        best_iou = 0.2
        for prev in previous:
            iou = _iou(det, prev)
            if iou > best_iou:
                best_iou = iou
                best = prev
        if best is None:
            smoothed.append(det)
        else:
            smoothed.append(
                FaceBox(
                    x=(det.x + best.x) / 2.0,
                    y=(det.y + best.y) / 2.0,
                    width=(det.width + best.width) / 2.0,
                    height=(det.height + best.height) / 2.0,
                    confidence=max(det.confidence, best.confidence),
                )
            )
    return smoothed


def _apply_mosaic(frame, box: FaceBox, expand: float, block: int) -> None:
    import cv2

    height, width = frame.shape[:2]
    cx = box.x + box.width / 2.0
    cy = box.y + box.height / 2.0
    w = box.width * expand
    h = box.height * expand
    x0 = max(0, int(math.floor(cx - w / 2.0)))
    y0 = max(0, int(math.floor(cy - h / 2.0)))
    x1 = min(width, int(math.ceil(cx + w / 2.0)))
    y1 = min(height, int(math.ceil(cy + h / 2.0)))
    if x1 - x0 < 1 or y1 - y0 < 1:
        return
    roi = frame[y0:y1, x0:x1]
    roi_h, roi_w = roi.shape[:2]
    small_w = max(1, roi_w // max(1, block))
    small_h = max(1, roi_h // max(1, block))
    small = cv2.resize(roi, (small_w, small_h), interpolation=cv2.INTER_AREA)
    frame[y0:y1, x0:x1] = cv2.resize(small, (roi_w, roi_h), interpolation=cv2.INTER_NEAREST)


def _format_rate(fps: float) -> str:
    return f"{fps:.6g}"


def mask_video(
    src: Path,
    dst: Path,
    *,
    detector: FaceDetector,
    width: int,
    height: int,
    box_expand: float | None = None,
    sample_interval: int | None = None,
    track_confidence_threshold: float | None = None,
    min_face_coverage: float | None = None,
    mosaic_block: int | None = None,
    progress_cb: Callable[[int], None] | None = None,
) -> MaskResult:
    """读取 src 逐帧打码并通过 ffmpeg 管道重编码为 H.264（音频从 src 复制）写入 dst。"""
    import cv2

    settings = get_settings()
    box_expand = settings.mask_box_expand if box_expand is None else box_expand
    sample_interval = max(
        1, settings.mask_sample_interval if sample_interval is None else sample_interval
    )
    track_confidence_threshold = (
        settings.mask_track_confidence_threshold
        if track_confidence_threshold is None
        else track_confidence_threshold
    )
    min_face_coverage = (
        settings.mask_min_face_coverage if min_face_coverage is None else min_face_coverage
    )
    mosaic_block = settings.mask_mosaic_block if mosaic_block is None else mosaic_block

    src = Path(src)
    dst = Path(dst)

    # 第一遍：采样帧检测 + 跨帧跟踪
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        raise MaskingError("无法打开视频文件")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0) or 25.0
    sampled: dict[int, list[FaceBox]] = {}
    frame_index = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if frame_index % sample_interval == 0:
                sampled[frame_index] = _detect(detector, frame, frame_index)
                if progress_cb and frame_index % (sample_interval * 30) == 0:
                    progress_cb(0)
            frame_index += 1
    finally:
        cap.release()

    total_frames = frame_index
    if total_frames == 0:
        raise MaskingError("视频没有可解码的画面")

    tracks = _build_tracks(sampled)
    covered = _track_covered_frames(tracks, total_frames, sample_interval)
    coverage = len(covered) / total_frames
    used_fallback = False

    if tracks and coverage >= track_confidence_threshold:
        boxes_lookup = _boxes_from_tracks(tracks, total_frames, sample_interval)
        track_count = len(tracks)
    else:
        # 跟踪置信度不足：回退逐帧检测
        used_fallback = True
        boxes_lookup = {}
        cap = cv2.VideoCapture(str(src))
        previous: list[FaceBox] = []
        idx = 0
        covered_count = 0
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                detections = _smooth_boxes(previous, _detect(detector, frame, idx))
                if detections:
                    covered_count += 1
                boxes_lookup[idx] = detections
                previous = detections
                idx += 1
        finally:
            cap.release()
        coverage = covered_count / total_frames
        track_count = len(tracks)
        if coverage < min_face_coverage:
            hint = "，未检测到人脸" if covered_count == 0 else ""
            raise MaskingError(
                f"人脸检测覆盖率不足（{coverage:.0%}{hint} < {min_face_coverage:.0%}），无法完成打码"
            )

    # 第二遍：逐帧打码并经 ffmpeg 管道编码
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        settings.ffmpeg_path, "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}",
        "-r", _format_rate(fps), "-i", "pipe:0",
        "-i", str(src),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-movflags", "+faststart",
        str(dst),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    cap = cv2.VideoCapture(str(src))
    idx = 0
    last_reported = -1
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if frame.shape[1] != width or frame.shape[0] != height:
                raise MaskingError(
                    f"解码画面尺寸 {frame.shape[1]}x{frame.shape[0]} 与素材元数据 {width}x{height} 不一致"
                )
            for box in boxes_lookup.get(idx, []):
                _apply_mosaic(frame, box, box_expand, mosaic_block)
            try:
                proc.stdin.write(frame.tobytes())
            except BrokenPipeError:
                break
            idx += 1
            if progress_cb:
                pct = 10 + int(90 * idx / total_frames)
                if pct >= last_reported + 5:
                    progress_cb(min(pct, 99))
                    last_reported = pct
    except Exception:
        cap.release()
        proc.kill()
        dst.unlink(missing_ok=True)
        raise
    finally:
        cap.release()
        try:
            proc.stdin.close()
        except Exception:
            pass

    try:
        stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        returncode = proc.wait(timeout=settings.transcode_timeout_seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        dst.unlink(missing_ok=True)
        raise MaskingError("打码视频编码超时")

    if returncode != 0 or not dst.exists():
        dst.unlink(missing_ok=True)
        lines = [line for line in stderr.strip().splitlines() if line.strip()]
        detail = lines[-1][-300:] if lines else "ffmpeg 编码失败"
        raise MaskingError(f"打码视频编码失败：{detail}")

    if progress_cb:
        progress_cb(100)
    return MaskResult(
        frames=total_frames,
        coverage=coverage,
        used_fallback=used_fallback,
        track_count=track_count,
        fps=fps,
    )
