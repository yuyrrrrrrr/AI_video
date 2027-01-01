"""镜头切分（ticket 04）：PySceneDetect ContentDetector。"""

from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings


class ShotDetectionError(Exception):
    """镜头切分失败。"""


@dataclass(frozen=True)
class Shot:
    index: int
    start_seconds: float
    end_seconds: float


def detect_shots(video_path: Path, *, threshold: float | None = None) -> list[Shot]:
    """对视频做镜头切分；没有检测到切点时返回单一整段镜头。"""
    try:
        from scenedetect import ContentDetector, SceneManager, open_video
    except ImportError as exc:
        raise ShotDetectionError("未安装 PySceneDetect（pip install scenedetect）") from exc

    settings = get_settings()
    chosen_threshold = settings.shot_detection_threshold if threshold is None else threshold
    try:
        video = open_video(str(video_path))
        manager = SceneManager()
        manager.add_detector(ContentDetector(threshold=chosen_threshold))
        manager.detect_scenes(video, show_progress=False)
        scene_list = manager.get_scene_list()
    except Exception as exc:
        raise ShotDetectionError(f"镜头切分失败：{exc}") from exc

    def _seconds(timecode) -> float:
        seconds = getattr(timecode, "seconds", None)
        if seconds is not None:
            return float(seconds)
        return float(timecode.get_seconds())

    if not scene_list:
        duration = 0.0
        try:
            duration = _seconds(video.duration)
        except Exception:
            pass
        return [Shot(index=0, start_seconds=0.0, end_seconds=round(duration, 3))]

    return [
        Shot(
            index=idx,
            start_seconds=round(_seconds(start), 3),
            end_seconds=round(_seconds(end), 3),
        )
        for idx, (start, end) in enumerate(scene_list)
    ]
