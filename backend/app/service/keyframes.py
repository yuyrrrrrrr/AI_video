"""关键帧抽取（ticket 04）：按镜头分布抽取，长边 ≤512px JPEG 质量约 80，只返回路径与哈希（不含 base64）。"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings
from app.service.shots import Shot


class KeyframeExtractionError(Exception):
    """关键帧抽取失败。"""


@dataclass(frozen=True)
class Keyframe:
    shot_index: int
    timestamp_seconds: float
    file_path: str
    sha256: str


def _allocate_frames(shots: list[Shot], max_frames: int) -> list[tuple[Shot, int]]:
    """把 max_frames 个名额分配到各镜头：镜头数够少时每个镜头至少 1 帧，其余按镜头时长比例分配。"""
    if not shots or max_frames <= 0:
        return []
    if len(shots) > max_frames:
        # 镜头比名额多：按位置均匀挑 max_frames 个镜头，各 1 帧
        step = len(shots) / max_frames
        return [(shots[int(i * step)], 1) for i in range(max_frames)]
    selection = [[shot, 1] for shot in shots]
    remaining = max_frames - len(shots)
    while remaining > 0:
        best = max(
            range(len(selection)),
            key=lambda i: (selection[i][0].end_seconds - selection[i][0].start_seconds)
            / selection[i][1],
        )
        selection[best][1] += 1
        remaining -= 1
    return [(shot, count) for shot, count in selection]


def extract_keyframes(
    video_path: Path,
    shots: list[Shot],
    out_dir: Path,
    *,
    max_frames: int | None = None,
    max_long_edge: int | None = None,
    jpeg_quality: int | None = None,
) -> list[Keyframe]:
    """从工作副本视频按镜头分布抽关键帧并落盘，返回关键帧路径与 sha256。"""
    import cv2

    settings = get_settings()
    max_frames = settings.keyframe_max_count if max_frames is None else max_frames
    max_long_edge = settings.keyframe_max_long_edge if max_long_edge is None else max_long_edge
    jpeg_quality = settings.keyframe_jpeg_quality if jpeg_quality is None else jpeg_quality

    valid_shots = [shot for shot in shots if shot.end_seconds > shot.start_seconds]
    if not valid_shots:
        raise KeyframeExtractionError("没有可用的镜头区间")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise KeyframeExtractionError("无法打开视频文件")

    keyframes: list[Keyframe] = []
    try:
        for shot, count in _allocate_frames(valid_shots, max_frames):
            duration = shot.end_seconds - shot.start_seconds
            for k in range(count):
                timestamp = shot.start_seconds + duration * (k + 0.5) / count
                cap.set(cv2.CAP_PROP_POS_MSEC, timestamp * 1000)
                ok, frame = cap.read()
                if not ok:
                    continue
                height, width = frame.shape[:2]
                scale = min(1.0, max_long_edge / max(height, width))
                if scale < 1.0:
                    frame = cv2.resize(
                        frame,
                        (max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
                        interpolation=cv2.INTER_AREA,
                    )
                ok, encoded = cv2.imencode(
                    ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), int(jpeg_quality)]
                )
                if not ok:
                    raise KeyframeExtractionError("关键帧 JPEG 编码失败")
                data = encoded.tobytes()
                file_path = out_dir / f"shot{shot.index:03d}_{k:02d}.jpg"
                file_path.write_bytes(data)
                keyframes.append(
                    Keyframe(
                        shot_index=shot.index,
                        timestamp_seconds=round(timestamp, 3),
                        file_path=str(file_path),
                        sha256=hashlib.sha256(data).hexdigest(),
                    )
                )
    finally:
        cap.release()
    return keyframes
