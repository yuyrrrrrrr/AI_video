from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.db.readiness import normalize_dsn
from app.service.face_detection import FaceBox, FaceDetectorError
from app.worker import run_pending_jobs_once


def job_rows() -> list[dict]:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        return conn.execute(
            "SELECT kind, status, error_message, progress, result FROM jobs ORDER BY kind"
        ).fetchall()


def clip_record(clip_id: str) -> dict:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        return conn.execute(
            "SELECT status, failure_reason, file_path, original_path FROM source_clips WHERE id = %s",
            (clip_id,),
        ).fetchone()


def drain(detector=None) -> int:
    processed = 0
    while run_pending_jobs_once(detector=detector, kinds=["transcode", "mask"]):
        processed += 1
        assert processed < 100
    return processed


def create_project(client) -> str:
    response = client.post("/api/v1/projects", json={"name": "肖像打码"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload(client, project_id: str, path: Path, needs_masking: bool | None = None) -> dict:
    data = {}
    if needs_masking is not None:
        data["needs_masking"] = "true" if needs_masking else "false"
    response = client.post(
        f"/api/v1/projects/{project_id}/clips",
        files=[("files", (path.name, path.read_bytes(), "video/mp4"))],
        data=data,
    )
    assert response.status_code == 201, response.text
    return response.json()[0]


class NoFaceDetector:
    def __init__(self) -> None:
        self.calls = 0

    def detect(self, frame_bgr, frame_index: int = 0):
        self.calls += 1
        return []


class FailingDetector:
    def detect(self, frame_bgr, frame_index: int = 0):
        raise FaceDetectorError("模型推理崩溃")


class FallbackDetector:
    """采样帧上检测不到人脸（触发回退），回退的逐帧检测每帧都能检测到。"""

    def __init__(self, sample_interval: int = 5) -> None:
        self.sample_interval = sample_interval
        self.calls: list[int] = []

    def detect(self, frame_bgr, frame_index: int = 0):
        self.calls.append(frame_index)
        if frame_index % self.sample_interval == 0:
            return []
        height, width = frame_bgr.shape[:2]
        return [FaceBox(x=width * 0.3, y=height * 0.3, width=width * 0.4, height=height * 0.4)]


def _read_first_frame(path: Path):
    import cv2

    cap = cv2.VideoCapture(str(path))
    ok, frame = cap.read()
    cap.release()
    assert ok, f"无法读取帧：{path}"
    return frame


def _mean_abs_diff(a, b) -> float:
    import numpy as np

    return float(np.abs(a.astype("int16") - b.astype("int16")).mean())


def test_masked_clip_flow_leaves_no_unmasked_remnants(
    client, app_env, sample_videos, fake_face_detector, probe_json
):
    project_id = create_project(client)
    source = sample_videos["portrait_20s.mp4"]()
    clip = upload(client, project_id, source)  # 默认 needs_masking=True
    clip_id = clip["id"]
    working = app_env / "projects" / project_id / "clips" / clip_id / "working.mp4"
    import_tmp = app_env / "import_tmp" / clip_id / "portrait_20s.mp4"

    # 第一步只跑 transcode：素材保持 processing，排队 mask 任务
    assert run_pending_jobs_once(detector=fake_face_detector) is True
    mid = client.get(f"/api/v1/clips/{clip_id}").json()
    assert mid["status"] == "processing"
    assert import_tmp.exists() and working.exists()
    assert {j["kind"] for j in job_rows()} == {"transcode", "mask"}

    # 第二步跑 mask：成功后 ready，未打码原件被删除，只剩打码版工作副本
    assert run_pending_jobs_once(detector=fake_face_detector) is True
    done = client.get(f"/api/v1/clips/{clip_id}").json()
    assert done["status"] == "ready"
    assert done["failure_reason"] is None
    assert not import_tmp.exists()
    assert sorted(p.name for p in working.parent.iterdir()) == ["working.mp4"]
    record = clip_record(clip_id)
    assert record["original_path"] is None
    assert record["file_path"].endswith("working.mp4")

    jobs = {j["kind"]: j for j in job_rows()}
    assert jobs["transcode"]["status"] == "succeeded"
    assert jobs["mask"]["status"] == "succeeded"
    assert jobs["mask"]["progress"] == 100
    assert jobs["mask"]["result"]["used_fallback"] is False
    assert jobs["mask"]["result"]["frames"] == 200

    # 编码规格与时长保持不变
    streams = {s["codec_type"]: s["codec_name"] for s in probe_json(working)["streams"]}
    assert streams == {"video": "h264", "audio": "aac"}
    assert abs(float(probe_json(working)["format"]["duration"]) - 20.0) <= 0.3

    # 人脸区域（框外扩 1.3 倍）被马赛克覆盖：中心区域变化明显，画面角落基本不变
    original_frame = _read_first_frame(source)
    masked_frame = _read_first_frame(working)
    height, width = original_frame.shape[:2]  # 90x160
    # fake 检测器框：中心 30%，外扩 1.3 倍后约占中心 39%×39%
    cx0, cx1 = int(width * 0.42), int(width * 0.58)
    cy0, cy1 = int(height * 0.42), int(height * 0.58)
    center_diff = _mean_abs_diff(
        original_frame[cy0:cy1, cx0:cx1], masked_frame[cy0:cy1, cx0:cx1]
    )
    corner_diff = _mean_abs_diff(original_frame[:10, :10], masked_frame[:10, :10])
    assert center_diff > 8.0, f"人脸区域马赛克差异过小：{center_diff}"
    assert corner_diff < 4.0, f"非人脸区域被改动：{corner_diff}"


def test_mask_failure_marks_failed_keeps_original_and_retry_succeeds(
    client, app_env, sample_videos, fake_face_detector
):
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]
    import_tmp = app_env / "import_tmp" / clip_id / "portrait_20s.mp4"
    working = app_env / "projects" / project_id / "clips" / clip_id / "working.mp4"

    assert drain(NoFaceDetector()) == 2
    failed = client.get(f"/api/v1/clips/{clip_id}").json()
    assert failed["status"] == "failed"
    assert "打码失败" in failed["failure_reason"]
    assert "覆盖率不足" in failed["failure_reason"]
    # 失败时保留导入临时目录原件与工作副本，便于重试；不残留临时文件
    assert import_tmp.exists()
    assert sorted(p.name for p in working.parent.iterdir()) == ["working.mp4"]
    jobs = {j["kind"]: j for j in job_rows()}
    assert jobs["mask"]["status"] == "failed"
    assert "覆盖率不足" in jobs["mask"]["error_message"]

    retried = client.post(f"/api/v1/clips/{clip_id}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "processing"  # 转码已完成，只重排队打码
    pending_kinds = [
        j["kind"] for j in job_rows() if j["kind"] == "mask" and j["status"] == "pending"
    ]
    assert len(pending_kinds) == 1

    assert drain(fake_face_detector) == 1
    assert client.get(f"/api/v1/clips/{clip_id}").json()["status"] == "ready"
    assert not import_tmp.exists()


def test_detector_error_marks_clip_failed(client, app_env, sample_videos):
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]

    assert drain(FailingDetector()) == 2
    failed = client.get(f"/api/v1/clips/{clip_id}").json()
    assert failed["status"] == "failed"
    assert "打码失败" in failed["failure_reason"]
    assert "人脸检测失败" in failed["failure_reason"]


def test_low_track_confidence_falls_back_to_per_frame_detection(
    client, app_env, sample_videos
):
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]
    detector = FallbackDetector(sample_interval=5)

    assert drain(detector) == 2
    assert client.get(f"/api/v1/clips/{clip_id}").json()["status"] == "ready"
    mask_job = next(j for j in job_rows() if j["kind"] == "mask")
    assert mask_job["result"]["used_fallback"] is True
    # 200 帧视频：采样扫描调用 0,5,10,...（40 次）+ 回退逐帧 0..199（200 次）
    assert len(detector.calls) == 40 + 200
    assert detector.calls.count(0) == 2


def test_unmasked_clip_skips_mask_job_and_keeps_original(
    client, app_env, sample_videos, probe_json
):
    project_id = create_project(client)
    source = sample_videos["portrait_20s.mp4"]()
    clip = upload(client, project_id, source, needs_masking=False)
    clip_id = clip["id"]

    assert drain() == 1  # 没有 detector 也能跑完：不产生 mask 任务
    assert client.get(f"/api/v1/clips/{clip_id}").json()["status"] == "ready"
    assert [j["kind"] for j in job_rows() if j["kind"] in ("transcode", "mask")] == ["transcode"]
    archived = app_env / "projects" / project_id / "clips" / clip_id / "original.mp4"
    working = app_env / "projects" / project_id / "clips" / clip_id / "working.mp4"
    assert archived.exists(), "不需要打码的素材应保留原件归档"
    # 未打码：画面与原视频基本一致（仅 H.264 重编码误差）
    diff = _mean_abs_diff(_read_first_frame(source), _read_first_frame(working))
    assert diff < 4.0, f"未打码素材画面被改动：{diff}"
    assert probe_json(working)["streams"]
