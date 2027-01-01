import uuid
from pathlib import Path

import psycopg

from app.db.readiness import normalize_dsn
from app.service import storage
from app.service.media import probe_media
from app.worker import run_pending_jobs_once


def drain_jobs(detector=None) -> int:
    """模拟独立 worker 把当前 pending 任务跑完。"""
    processed = 0
    while run_pending_jobs_once(detector=detector, kinds=["transcode", "mask"]):
        processed += 1
        assert processed < 100
    return processed


def create_project(client, name: str = "门店素材项目") -> str:
    response = client.post("/api/v1/projects", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload_files(client, project_id: str, paths: list[Path], needs_masking: list[bool] | None = None):
    files = [("files", (path.name, path.read_bytes(), "video/mp4")) for path in paths]
    data: dict = {}
    if needs_masking is not None:
        data["needs_masking"] = ["true" if flag else "false" for flag in needs_masking]
    return client.post(f"/api/v1/projects/{project_id}/clips", files=files, data=data)


def fetch_clip(client, clip_id: str) -> dict:
    response = client.get(f"/api/v1/clips/{clip_id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_upload_creates_uploaded_clip_and_transcode_job_then_worker_makes_it_ready(
    client, app_env, sample_videos, fake_face_detector
):
    project_id = create_project(client)
    video = sample_videos["portrait_20s.mp4"]()

    response = upload_files(client, project_id, [video])
    assert response.status_code == 201, response.text
    clips = response.json()
    assert len(clips) == 1
    clip = clips[0]
    assert clip["original_filename"] == "portrait_20s.mp4"
    assert clip["needs_masking"] is True  # 默认开启
    assert clip["status"] == "uploaded"
    assert clip["duration_seconds"] == 20.0
    assert (clip["width"], clip["height"]) == (90, 160)
    assert clip["rotation_degrees"] == 0

    # 需要打码的原件只在导入临时目录；尚无工作副本
    clip_id = clip["id"]
    import_tmp = app_env / "import_tmp" / clip_id / "portrait_20s.mp4"
    assert import_tmp.exists()
    assert not (app_env / "projects" / project_id / "clips" / clip_id / "working.mp4").exists()

    # 转码走独立的 jobs.transcode 任务
    jobs = query_jobs()
    assert [(j["kind"], j["status"]) for j in jobs] == [("transcode", "pending")]
    assert jobs[0]["payload"]["clip_id"] == clip_id

    # 上传接口返回 uploaded，处理前可修改标注
    assert fetch_clip(client, clip_id)["status"] == "uploaded"

    # 需要打码：transcode → mask 两个任务依次执行
    assert drain_jobs(fake_face_detector) == 2

    ready = fetch_clip(client, clip_id)
    assert ready["status"] == "ready"
    assert ready["failure_reason"] is None
    assert ready["duration_seconds"] == 20.0
    assert (ready["width"], ready["height"]) == (90, 160)
    statuses = {
        j["kind"]: j["status"] for j in query_jobs() if j["kind"] in ("transcode", "mask")
    }
    assert statuses == {"transcode": "succeeded", "mask": "succeeded"}

    working = app_env / "projects" / project_id / "clips" / clip_id / "working.mp4"
    assert working.exists()
    info = probe_media_codes(working)
    assert info == ("h264", "aac")
    # 打码成功后未打码原件已删除，clip 目录只留打码版工作副本
    assert not import_tmp.exists()
    assert sorted(p.name for p in working.parent.iterdir()) == ["working.mp4"]


def query_jobs() -> list[dict]:
    from psycopg.rows import dict_row

    from app.config import get_settings

    with psycopg.connect(normalize_dsn(get_settings().database_url), row_factory=dict_row) as conn:
        return conn.execute("SELECT kind, status, payload FROM jobs ORDER BY created_at").fetchall()


def probe_media_codes(path: Path) -> tuple[str | None, str | None]:
    import json
    import subprocess

    from app.config import get_settings

    ffprobe = get_settings().ffprobe_path
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_streams", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    streams = json.loads(proc.stdout)["streams"]
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return (
        video.get("codec_name") if video else None,
        audio.get("codec_name") if audio else None,
    )


def test_upload_needs_masking_false_archives_original_and_creates_working_copy(
    client, app_env, sample_videos
):
    project_id = create_project(client)
    video = sample_videos["portrait_20s.mp4"]()

    response = upload_files(client, project_id, [video], needs_masking=[False])
    assert response.status_code == 201, response.text
    clip = response.json()[0]
    clip_id = clip["id"]
    assert clip["needs_masking"] is False

    # 不需要打码：原件归档在项目目录，导入临时目录不残留
    archived = app_env / "projects" / project_id / "clips" / clip_id / "original.mp4"
    assert archived.exists()
    assert archived.read_bytes() == video.read_bytes()
    assert not (app_env / "import_tmp" / clip_id / "portrait_20s.mp4").exists()

    assert drain_jobs() == 1
    assert fetch_clip(client, clip_id)["status"] == "ready"
    working = app_env / "projects" / project_id / "clips" / clip_id / "working.mp4"
    assert working.exists()
    assert probe_media_codes(working) == ("h264", "aac")


def test_upload_mov_format_supported_and_batch_masking_flags_apply_per_file(
    client, app_env, sample_videos, fake_face_detector
):
    project_id = create_project(client)
    portrait = sample_videos["portrait_20s.mp4"]()
    landscape = sample_videos["landscape_20s.mov"]()

    response = upload_files(client, project_id, [portrait, landscape], needs_masking=[True, False])
    assert response.status_code == 201, response.text
    clips = response.json()
    assert [(c["original_filename"], c["needs_masking"]) for c in clips] == [
        ("portrait_20s.mp4", True),
        ("landscape_20s.mov", False),
    ]
    assert (clips[1]["width"], clips[1]["height"]) == (160, 90)

    assert drain_jobs(fake_face_detector) == 3  # 打码素材 transcode+mask；未打码素材 transcode
    project = client.get(f"/api/v1/projects/{project_id}").json()
    assert [c["status"] for c in project["clips"]] == ["ready", "ready"]
    working = app_env / "projects" / project_id / "clips" / clips[1]["id"] / "working.mp4"
    assert probe_media_codes(working) == ("h264", "aac")


def test_rotated_video_dimensions_are_normalized(client, app_env, sample_videos, fake_face_detector):
    project_id = create_project(client)
    rotated = sample_videos["rotated_20s.mp4"]()

    response = upload_files(client, project_id, [rotated])
    assert response.status_code == 201, response.text
    clip = response.json()[0]
    # 横屏编码 160x90 + rotation 90 → 归一化后竖屏 90x160
    assert clip["rotation_degrees"] in (90, 270)
    assert (clip["width"], clip["height"]) == (90, 160)

    assert drain_jobs(fake_face_detector) == 2
    assert fetch_clip(client, clip["id"])["width"] == 90
    working = app_env / "projects" / project_id / "clips" / clip["id"] / "working.mp4"
    info = probe_media(working)
    assert (info.width, info.height) == (90, 160)  # 工作副本已是竖直画面
    assert info.rotation_degrees == 0


def test_silent_video_working_copy_still_has_aac_audio(client, app_env, sample_videos):
    project_id = create_project(client)
    silent = sample_videos["silent_16s.mp4"]()

    response = upload_files(client, project_id, [silent], needs_masking=[False])
    assert response.status_code == 201, response.text
    clip = response.json()[0]
    assert drain_jobs() == 1
    assert fetch_clip(client, clip["id"])["status"] == "ready"
    working = app_env / "projects" / project_id / "clips" / clip["id"] / "working.mp4"
    assert probe_media_codes(working) == ("h264", "aac")


def test_upload_rejects_unsupported_format(client, sample_videos):
    project_id = create_project(client)
    response = client.post(
        f"/api/v1/projects/{project_id}/clips",
        files=[("files", ("notes.txt", b"hello", "text/plain"))],
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "unsupported_format"
    assert "mp4" in error["message"] and "mov" in error["message"]
    assert client.get(f"/api/v1/projects/{project_id}").json()["clips"] == []


def test_upload_rejects_unparseable_media_and_cleans_temp_files(client, app_env):
    project_id = create_project(client)
    response = client.post(
        f"/api/v1/projects/{project_id}/clips",
        files=[("files", ("broken.mp4", b"this is not a video", "video/mp4"))],
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_media"
    assert "broken.mp4" in error["message"]
    clips = client.get(f"/api/v1/projects/{project_id}").json()["clips"]
    assert clips == []
    import_tmp = app_env / "import_tmp"
    assert not import_tmp.exists() or list(import_tmp.iterdir()) == []


def test_upload_rejects_duration_out_of_range(client, app_env, sample_videos):
    project_id = create_project(client)
    short = sample_videos["short_5s.mp4"]()
    long = sample_videos["long_181s.mp4"]()

    for path, seconds in ((short, "5"), (long, "181")):
        response = upload_files(client, project_id, [path])
        assert response.status_code == 400
        error = response.json()["error"]
        assert error["code"] == "clip_duration_out_of_range"
        assert "15" in error["message"] and "180" in error["message"]
        assert path.name in error["message"]

    assert client.get(f"/api/v1/projects/{project_id}").json()["clips"] == []


def test_upload_enforces_max_clips_per_project_atomically(client, sample_videos):
    project_id = create_project(client)
    portrait = sample_videos["portrait_20s.mp4"]()

    response = upload_files(client, project_id, [portrait] * 20)
    assert response.status_code == 201, response.text
    assert len(response.json()) == 20

    extra = upload_files(client, project_id, [portrait])
    assert extra.status_code == 400
    error = extra.json()["error"]
    assert error["code"] == "clip_limit_exceeded"
    assert "20" in error["message"]
    assert len(client.get(f"/api/v1/projects/{project_id}").json()["clips"]) == 20


def test_upload_rejects_file_over_size_limit_without_leaving_clip(
    client, app_env, sample_videos, monkeypatch
):
    from app.config import get_settings

    monkeypatch.setenv("AI_VIDEOS_MAX_UPLOAD_BYTES", "1000")
    get_settings.cache_clear()

    project_id = create_project(client)
    portrait = sample_videos["portrait_20s.mp4"]()
    assert portrait.stat().st_size > 1000

    response = upload_files(client, project_id, [portrait])
    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "file_too_large"
    assert "大小限制" in error["message"]
    assert client.get(f"/api/v1/projects/{project_id}").json()["clips"] == []
    assert not (app_env / "import_tmp").exists() or list((app_env / "import_tmp").iterdir()) == []


def test_upload_validates_needs_masking_count_and_missing_project(client, sample_videos):
    portrait = sample_videos["portrait_20s.mp4"]()
    missing_project = client.post(
        f"/api/v1/projects/{uuid.uuid4()}/clips",
        files=[("files", (portrait.name, portrait.read_bytes(), "video/mp4"))],
    )
    assert missing_project.status_code == 404
    assert missing_project.json()["error"]["code"] == "project_not_found"

    project_id = create_project(client)
    mismatch = upload_files(client, project_id, [portrait, portrait], needs_masking=[True])
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "validation_error"
    assert client.get(f"/api/v1/projects/{project_id}").json()["clips"] == []
