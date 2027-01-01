"""人脸检测端口与 YuNet（ONNX）适配器。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.config import get_settings


class FaceDetectorError(Exception):
    """人脸检测失败（模型加载失败 / 推理异常）。"""


@dataclass(frozen=True)
class FaceBox:
    x: float
    y: float
    width: float
    height: float
    confidence: float = 1.0


class FaceDetector(Protocol):
    def detect(self, frame_bgr: Any, frame_index: int = 0) -> list[FaceBox]: ...


class YuNetFaceDetector:
    """OpenCV FaceDetectorYN 加载 YuNet ONNX 模型做人脸检测。"""

    def __init__(self, model_path: str | Path, score_threshold: float = 0.6) -> None:
        import cv2

        path = Path(model_path)
        if not path.exists():
            raise FaceDetectorError(f"人脸检测模型不存在：{path}")
        self._cv2 = cv2
        try:
            self._detector = cv2.FaceDetectorYN.create(
                str(path), "", (320, 320), score_threshold, 0.3, 5000
            )
        except Exception as exc:
            raise FaceDetectorError(f"加载人脸检测模型失败：{exc}") from exc

    def detect(self, frame_bgr: Any, frame_index: int = 0) -> list[FaceBox]:
        try:
            height, width = frame_bgr.shape[:2]
            self._detector.setInputSize((width, height))
            _, faces = self._detector.detect(frame_bgr)
        except Exception as exc:
            raise FaceDetectorError(f"人脸检测推理失败：{exc}") from exc
        if faces is None:
            return []
        return [
            FaceBox(
                x=float(row[0]),
                y=float(row[1]),
                width=float(row[2]),
                height=float(row[3]),
                confidence=float(row[-1]),
            )
            for row in faces
        ]


def get_face_detector() -> FaceDetector:
    settings = get_settings()
    return YuNetFaceDetector(
        settings.face_detector_model_path,
        settings.face_detector_score_threshold,
    )
