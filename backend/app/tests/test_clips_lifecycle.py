import uuid
from pathlib import Path

import psycopg

from app.db.readiness import normalize_dsn
from app.worker import run_pending_jobs_once


def drain_jobs(detector=None) -> int:
    processed = 0
    while run_pending_jobs_once(detector=detector, kinds=["transcode", "mask"]):
        processed += 1
        assert processed < 100
    return processed


def create_project(client) -> str:
    response = client.post("/api/v1/projects", json={"name": "素材生命周期"})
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


def test_needs_masking_can_be_changed_before_processing_and_is_locked_after(
    client, app_env, sample_videos, fake_face_detector
):
    project_id = create_project(client)
    video = sample_videos["portrait_20s.mp4"]()
    clip = upload(client, project_id, video)
    clip_id = clip["id"]
    assert clip["needs_masking"] is True

    archived = app_env / "projects" / project_id / "clips" / clip_id / "original.mp4"
    import_tmp = app_env / "import_tmp" / clip_id / "portrait_20s.mp4"

    to_false = client.patch(f"/api/v1/clips/{clip_id}", json={"needs_masking": False})
    assert to_false.status_code == 200, to_false.text
    assert to_false.json()["needs_masking"] is False
    assert archived.exists() and archived.read_bytes() == video.read_bytes()
    assert not import_tmp.exists()

    to_true = client.patch(f"/api/v1/clips/{clip_id}", json={"needs_masking": True})
    assert to_true.status_code == 200
    assert to_true.json()["needs_masking"] is True
    assert import_tmp.exists() and not archived.exists()

    assert drain_jobs(fake_face_detector) == 2
    assert client.get(f"/api/v1/clips/{clip_id}").json()["status"] == "ready"

    locked = client.patch(f"/api/v1/clips/{clip_id}", json={"needs_masking": False})
    assert locked.status_code == 409
    assert locked.json()["error"]["code"] == "clip_not_modifiable"
    assert "无法修改" in locked.json()["error"]["message"]
    assert client.get(f"/api/v1/clips/{clip_id}").json()["needs_masking"] is True


def test_failed_transcode_can_be_retried(client, app_env, sample_videos):
    project_id = create_project(client)
    video = sample_videos["portrait_20s.mp4"]()
    clip = upload(client, project_id, video, needs_masking=False)
    clip_id = clip["id"]
    archived = app_env / "projects" / project_id / "clips" / clip_id / "original.mp4"
    saved = archived.read_bytes()
    archived.unlink()  # 模拟处理时原始文件丢失导致转码失败

    assert drain_jobs() == 1
    failed = client.get(f"/api/v1/clips/{clip_id}").json()
    assert failed["status"] == "failed"
    assert "转码失败" in failed["failure_reason"]

    retried = client.post(f"/api/v1/clips/{clip_id}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "uploaded"
    assert retried.json()["failure_reason"] is None

    archived.write_bytes(saved)
    assert drain_jobs() == 1
    assert client.get(f"/api/v1/clips/{clip_id}").json()["status"] == "ready"

    not_failed = client.post(f"/api/v1/clips/{clip_id}/retry")
    assert not_failed.status_code == 409
    assert not_failed.json()["error"]["code"] == "clip_not_failed"


def test_delete_unreferenced_clip_removes_record_and_files(
    client, app_env, sample_videos, fake_face_detector
):
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]
    assert drain_jobs(fake_face_detector) == 2

    deleted = client.delete(f"/api/v1/clips/{clip_id}")
    assert deleted.status_code == 204
    missing = client.get(f"/api/v1/clips/{clip_id}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "clip_not_found"
    assert not (app_env / "projects" / project_id / "clips" / clip_id).exists()
    assert not (app_env / "import_tmp" / clip_id).exists()
    assert client.get(f"/api/v1/projects/{project_id}").json()["clips"] == []


def test_delete_clip_referenced_by_draft_is_blocked(client, app_env, sample_videos):
    from app.config import get_settings

    project_id = create_project(client)
    clip_id = upload(client, project_id, sample_videos["portrait_20s.mp4"]())["id"]

    with psycopg.connect(normalize_dsn(get_settings().database_url)) as conn:
        draft_id = conn.execute(
            "INSERT INTO drafts (project_id, target_duration_seconds) VALUES (%s, 30) RETURNING id",
            (project_id,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO draft_segments (draft_id, clip_id, order_index, "
            "source_start_seconds, source_end_seconds) VALUES (%s, %s, 0, 0, 5)",
            (str(draft_id), clip_id),
        )
        conn.commit()

    blocked = client.delete(f"/api/v1/clips/{clip_id}")
    assert blocked.status_code == 409
    error = blocked.json()["error"]
    assert error["code"] == "clip_referenced_by_draft"
    assert error["message"] == "该素材已被草稿引用，请先删除相关草稿"
    assert client.get(f"/api/v1/clips/{clip_id}").status_code == 200


def test_preview_media_supports_http_range(client, app_env, sample_videos):
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"](), needs_masking=False)
    clip_id = clip["id"]

    not_ready = client.get(f"/api/v1/clips/{clip_id}/media")
    assert not_ready.status_code == 409
    assert not_ready.json()["error"]["code"] == "clip_not_ready"

    assert drain_jobs() == 1
    working = app_env / "projects" / project_id / "clips" / clip_id / "working.mp4"
    payload = working.read_bytes()
    size = len(payload)

    full = client.get(f"/api/v1/clips/{clip_id}/media")
    assert full.status_code == 200
    assert full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-type"] == "video/mp4"
    assert int(full.headers["content-length"]) == size
    assert full.content == payload

    head = client.get(f"/api/v1/clips/{clip_id}/media", headers={"Range": "bytes=0-99"})
    assert head.status_code == 206
    assert head.headers["content-range"] == f"bytes 0-99/{size}"
    assert int(head.headers["content-length"]) == 100
    assert head.content == payload[:100]

    tail = client.get(
        f"/api/v1/clips/{clip_id}/media", headers={"Range": f"bytes={size - 50}-"}
    )
    assert tail.status_code == 206
    assert tail.headers["content-range"] == f"bytes {size - 50}-{size - 1}/{size}"
    assert tail.content == payload[-50:]

    suffix = client.get(f"/api/v1/clips/{clip_id}/media", headers={"Range": "bytes=-40"})
    assert suffix.status_code == 206
    assert suffix.content == payload[-40:]

    invalid = client.get(
        f"/api/v1/clips/{clip_id}/media", headers={"Range": f"bytes={size + 10}-"}
    )
    assert invalid.status_code == 416
    assert invalid.headers["content-range"] == f"bytes */{size}"

    missing = client.get(f"/api/v1/clips/{uuid.uuid4()}/media")
    assert missing.status_code == 404


def test_delete_project_removes_clip_files_and_records(
    client, app_env, sample_videos, fake_face_detector
):
    project_id = create_project(client)
    masked = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    plain = upload(
        client, project_id, sample_videos["landscape_20s.mov"](), needs_masking=False
    )
    assert drain_jobs(fake_face_detector) == 3

    deleted = client.delete(f"/api/v1/projects/{project_id}")
    assert deleted.status_code == 204

    assert not (app_env / "projects" / project_id).exists()
    for clip in (masked, plain):
        assert not (app_env / "import_tmp" / clip["id"]).exists()
        assert client.get(f"/api/v1/clips/{clip['id']}").status_code == 404
