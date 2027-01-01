"""真实人脸检测契约测试：YuNet ONNX 模型 + 公开测试人脸图（NASA 宇航员头像，公有领域）。"""

import subprocess
from pathlib import Path

import pytest

from app.config import get_settings
from app.service.masking import mask_video

FIXTURE = Path(__file__).parent / "fixtures" / "astronaut_face.jpg"


@pytest.fixture
def real_detector():
    get_settings.cache_clear()
    settings = get_settings()
    model_path = settings.face_detector_model_path
    if not model_path.exists():
        pytest.skip(f"人脸检测模型不存在：{model_path}")
    from app.service.face_detection import YuNetFaceDetector

    return YuNetFaceDetector(model_path, settings.face_detector_score_threshold)


def _read_first_frame(path: Path):
    import cv2

    cap = cv2.VideoCapture(str(path))
    ok, frame = cap.read()
    cap.release()
    assert ok
    return frame


def test_yunet_detects_face_in_public_test_image(real_detector):
    import cv2

    image = cv2.imread(str(FIXTURE))
    assert image is not None and image.shape[:2] == (320, 320)
    boxes = real_detector.detect(image, 0)
    assert boxes, "YuNet 未在测试人脸图上检测到人脸"
    best = max(boxes, key=lambda box: box.confidence)
    assert best.confidence >= 0.6
    assert best.width >= 20 and best.height >= 20
    center_x = best.x + best.width / 2
    center_y = best.y + best.height / 2
    # 独立事实：宇航员头像位于画面中上部（测试图片 320x320）
    assert 80 < center_x < 240
    assert 20 < center_y < 180


def test_mask_video_with_real_detector_masks_face_and_preserves_duration(
    tmp_path, ffmpeg_tools, real_detector, probe_json
):
    import numpy as np

    ffmpeg, _ = ffmpeg_tools
    src = tmp_path / "face.mp4"
    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-loop", "1", "-framerate", "10", "-i", str(FIXTURE),
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-t", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(src),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stderr

    dst = tmp_path / "masked.mp4"
    result = mask_video(src, dst, detector=real_detector, width=320, height=320)

    assert result.frames == 20
    assert result.coverage >= 0.2
    info = probe_json(dst)
    assert abs(float(info["format"]["duration"]) - 2.0) <= 0.3
    streams = {s["codec_type"]: s["codec_name"] for s in info["streams"]}
    assert streams == {"video": "h264", "audio": "aac"}

    original = _read_first_frame(src)
    masked = _read_first_frame(dst)
    # 真实检测框大约在头像脸部（测试图 320x320 中上部）
    face_diff = float(
        np.abs(
            original[60:140, 130:200].astype("int16") - masked[60:140, 130:200].astype("int16")
        ).mean()
    )
    corner_diff = float(
        np.abs(original[:30, :30].astype("int16") - masked[:30, :30].astype("int16")).mean()
    )
    assert face_diff > 8.0, f"人脸区域未被明显打码：{face_diff}"
    assert corner_diff < 4.0, f"非人脸区域被改动：{corner_diff}"
