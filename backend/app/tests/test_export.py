import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.db.readiness import normalize_dsn
from app.service.export_render import build_ass
from app.tests.test_llm_factory import set_llm_env
from app.worker import run_pending_jobs_once


def drain_kinds(*, kinds, detector=None) -> int:
    processed = 0
    while run_pending_jobs_once(kinds=kinds, detector=detector):
        processed += 1
        assert processed < 50
    return processed


def create_project(client) -> str:
    response = client.post("/api/v1/projects", json={"name": "成片导出项目"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload_ready(client, project_id: str, path: Path, *, needs_masking: bool = False, detector=None) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/clips",
        files=[("files", (path.name, path.read_bytes(), "video/mp4"))],
        data={"needs_masking": "true" if needs_masking else "false"},
    )
    assert response.status_code == 201, response.text
    clip = response.json()[0]
    drain_kinds(kinds=["transcode", "mask"], detector=detector)
    ready = client.get(f"/api/v1/clips/{clip['id']}").json()
    assert ready["status"] == "ready", ready
    return ready


def insert_draft(
    project_id: str,
    *,
    segments: list[tuple[str, float, float]],
    subtitles: list[tuple[float, float, str]],
    category: str = "知识科普",
    category_source: str = "llm",
) -> str:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        draft_id = str(
            conn.execute(
                "INSERT INTO drafts (project_id, title, target_duration_seconds, content_category, "
                "category_source, includes_disclaimer) VALUES (%s, '候选 1', 15, %s, %s, %s) "
                "RETURNING id",
                (project_id, category, category_source, category == "知识科普"),
            ).fetchone()["id"]
        )
        for index, (clip_id, start, end) in enumerate(segments):
            conn.execute(
                "INSERT INTO draft_segments (draft_id, clip_id, order_index, source_start_seconds, "
                "source_end_seconds) VALUES (%s, %s, %s, %s, %s)",
                (draft_id, clip_id, index, start, end),
            )
        for index, (start, end, text) in enumerate(subtitles):
            conn.execute(
                "INSERT INTO draft_subtitles (draft_id, order_index, start_seconds, end_seconds, text) "
                "VALUES (%s, %s, %s, %s, %s)",
                (draft_id, index, start, end, text),
            )
        conn.commit()
    return draft_id


def draft_subtitles(client, draft_id: str) -> list[dict]:
    return client.get(f"/api/v1/drafts/{draft_id}").json()["subtitles"]


def test_export_requires_compliance_ack_or_edit_then_renders_valid_mp4_and_range_download(
    client, app_env, sample_videos
):
    project_id = create_project(client)
    portrait = upload_ready(client, project_id, sample_videos["portrait_20s.mp4"]())
    landscape = upload_ready(client, project_id, sample_videos["landscape_20s.mov"]())
    draft_id = insert_draft(
        project_id,
        segments=[(portrait["id"], 0.0, 2.5), (landscape["id"], 0.0, 2.5)],
        subtitles=[
            (0.3, 2.0, "这个方法可以根治失眠"),
            (2.6, 4.5, "艾灸可以温经散寒"),
        ],
        category="知识科普",
    )

    blocked = client.post(f"/api/v1/drafts/{draft_id}/exports")
    assert blocked.status_code == 409
    error = blocked.json()["error"]
    assert error["code"] == "compliance_not_acknowledged"
    assert "确认" in error["message"]
    assert error["details"]["hits"][0]["term"] == "根治"
    assert client.get(f"/api/v1/drafts/{draft_id}/exports").json() == []

    # 修改命中字幕（去掉违禁词）后可以导出
    first_subtitle = draft_subtitles(client, draft_id)[0]
    fixed = client.patch(
        f"/api/v1/drafts/{draft_id}/subtitles/{first_subtitle['id']}",
        json={"text": "这个方法可以改善睡眠"},
    )
    assert fixed.status_code == 200

    created = client.post(f"/api/v1/drafts/{draft_id}/exports")
    assert created.status_code == 202, created.text
    export = created.json()
    export_id = export["id"]
    assert export["status"] == "pending"
    assert export["progress"] == 0
    assert export["draft_id"] == draft_id

    conflict = client.post(f"/api/v1/drafts/{draft_id}/exports")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "export_in_progress"

    not_ready = client.get(f"/api/v1/exports/{export_id}/download")
    assert not_ready.status_code == 409
    assert not_ready.json()["error"]["code"] == "export_not_ready"

    assert drain_kinds(kinds=["export"]) == 1

    done = client.get(f"/api/v1/exports/{export_id}").json()
    assert done["status"] == "succeeded"
    assert done["progress"] == 100
    assert done["error_message"] is None
    assert done["finished_at"] is not None
    assert done["output_path"] == f"exports/{export_id}/final.mp4"

    output = app_env / done["output_path"]
    assert output.exists() and output.stat().st_size > 10_000
    probe = subprocess.run(
        [
            get_settings().ffprobe_path, "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(output),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    import json as _json

    info = _json.loads(probe.stdout)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert (int(video["width"]), int(video["height"])) == (1080, 1920)
    assert video["codec_name"] == "h264"
    assert video["avg_frame_rate"] in ("30/1", "60/2")
    assert audio["codec_name"] == "aac"
    assert int(audio["sample_rate"]) == 48000
    duration = float(info["format"]["duration"])
    assert abs(duration - 5.0) <= 0.35, f"成片总时长应与草稿一致（5.0 秒），实际 {duration}"

    # 导出任务记录
    export_jobs = client.get(
        f"/api/v1/projects/{project_id}/jobs", params={"kind": "export"}
    ).json()
    assert len(export_jobs) == 1
    assert export_jobs[0]["status"] == "succeeded"
    assert export_jobs[0]["progress"] == 100
    assert client.get(f"/api/v1/projects/{project_id}/exports").json()[0]["id"] == export_id

    # 下载（支持 Range）
    payload = output.read_bytes()
    size = len(payload)
    full = client.get(f"/api/v1/exports/{export_id}/download")
    assert full.status_code == 200
    assert full.headers["content-type"] == "video/mp4"
    assert full.headers["accept-ranges"] == "bytes"
    assert int(full.headers["content-length"]) == size
    assert full.content == payload

    part = client.get(f"/api/v1/exports/{export_id}/download", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206
    assert part.headers["content-range"] == f"bytes 0-99/{size}"
    assert part.content == payload[:100]

    invalid = client.get(
        f"/api/v1/exports/{export_id}/download", headers={"Range": f"bytes={size + 10}-"}
    )
    assert invalid.status_code == 416
    assert invalid.headers["content-range"] == f"bytes */{size}"


def test_landscape_center_crop_disclaimer_window_and_duration(
    client, app_env, ffmpeg_tools
):
    ffmpeg, _ = ffmpeg_tools
    project_id = create_project(client)
    source = app_env.parent / "landscape_green_center.mp4"
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=green:s=160x90:r=10:d=15",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=15",
            "-vf", "drawbox=x=0:y=0:w=40:h=90:color=red:t=fill,"
                   "drawbox=x=120:y=0:w=40:h=90:color=red:t=fill",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(source),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    clip = upload_ready(client, project_id, source)
    assert (clip["width"], clip["height"]) == (160, 90)

    draft_id = insert_draft(
        project_id,
        segments=[(clip["id"], 0.0, 4.0)],
        subtitles=[(0.2, 1.5, "欢迎来到中医养生馆")],
        category="知识科普",
    )
    created = client.post(f"/api/v1/drafts/{draft_id}/exports")
    assert created.status_code == 202, created.text
    export_id = created.json()["id"]
    assert drain_kinds(kinds=["export"]) == 1

    done = client.get(f"/api/v1/exports/{export_id}").json()
    assert done["status"] == "succeeded", done
    output = app_env / done["output_path"]

    # 科普提示语叠加在最后 3 秒（4.0 秒成片 → 1.0–4.0 秒），不延长总时长
    ass_text = (output.parent / "subs.ass").read_text(encoding="utf-8")
    assert "Dialogue: 0,0:00:00.20,0:00:01.50,Default" in ass_text
    assert "欢迎来到中医养生馆" in ass_text
    assert "Dialogue: 0,0:00:01.00,0:00:04.00,Disclaimer" in ass_text
    assert "本内容为知识科普" in ass_text

    probe = subprocess.run(
        [
            get_settings().ffprobe_path, "-v", "error", "-show_entries",
            "format=duration", "-of", "default=nw=1:nk=1", str(output),
        ],
        capture_output=True, text=True, check=True,
    )
    duration = float(probe.stdout.strip())
    assert abs(duration - 4.0) <= 0.35, f"提示语不应延长成片时长，实际 {duration}"

    # 横屏素材居中裁切为 9:16：画面左右红边被裁掉，中心与边缘均应为绿色
    import cv2

    cap = cv2.VideoCapture(str(output))
    ok, frame = cap.read()
    cap.release()
    assert ok and frame.shape[:2] == (1920, 1080)
    for x, y in ((540, 960), (10, 960), (1070, 960)):
        b, g, r = (int(v) for v in frame[y, x])
        assert g > r + 40 and g > b + 40, f"像素 ({x},{y}) 应为居中裁切后的绿色背景：{(b, g, r)}"


def test_export_uses_masked_working_copy_and_retry_after_failure(
    client, app_env, sample_videos, fake_face_detector
):
    project_id = create_project(client)
    masked_clip = upload_ready(
        client,
        project_id,
        sample_videos["portrait_20s.mp4"](),
        needs_masking=True,
        detector=fake_face_detector,
    )
    assert not (app_env / "import_tmp" / masked_clip["id"]).exists()
    working = app_env / "projects" / project_id / "clips" / masked_clip["id"] / "working.mp4"
    assert sorted(p.name for p in working.parent.iterdir()) == ["working.mp4"]

    draft_id = insert_draft(
        project_id,
        segments=[(masked_clip["id"], 0.0, 1.5)],
        subtitles=[(0.2, 1.2, "欢迎到店体验")],
        category="店面宣传",
    )
    backup = app_env.parent / "working_backup.mp4"
    shutil.copyfile(working, backup)
    working.unlink()  # 制造渲染失败：素材工作副本缺失

    created = client.post(f"/api/v1/drafts/{draft_id}/exports")
    assert created.status_code == 202, created.text
    export_id = created.json()["id"]
    assert drain_kinds(kinds=["export"]) == 1

    failed = client.get(f"/api/v1/exports/{export_id}").json()
    assert failed["status"] == "failed"
    assert failed["error_message"]
    assert failed["finished_at"] is not None
    assert client.get(f"/api/v1/exports/{export_id}/download").status_code == 409

    # 恢复素材后重试导出成功
    shutil.copyfile(backup, working)
    retried = client.post(f"/api/v1/exports/{export_id}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "pending"
    assert retried.json()["error_message"] is None
    assert drain_kinds(kinds=["export"]) == 1
    succeeded = client.get(f"/api/v1/exports/{export_id}").json()
    assert succeeded["status"] == "succeeded"
    output = app_env / succeeded["output_path"]
    assert output.exists()
    # 不需要科普提示语：ASS 中不应有 Disclaimer 对话行
    ass_text = (output.parent / "subs.ass").read_text(encoding="utf-8")
    assert ",Disclaimer,," not in ass_text

    not_failed = client.post(f"/api/v1/exports/{export_id}/retry")
    assert not_failed.status_code == 409
    assert not_failed.json()["error"]["code"] == "export_not_failed"

    # 404 场景
    assert client.get(f"/api/v1/exports/{uuid4()}").status_code == 404
    assert client.post("/api/v1/exports/" + str(uuid4()) + "/retry").status_code == 404
    assert client.post(f"/api/v1/drafts/{uuid4()}/exports").status_code == 404


def test_build_ass_only_adds_disclaimer_for_knowledge_category():
    base_draft = {
        "subtitles": [{"start_seconds": 0.0, "end_seconds": 2.0, "text": "第一句字幕"}],
        "total_duration_seconds": 10.0,
    }
    knowledge = build_ass({**base_draft, "includes_disclaimer": True}, font_name="Noto Sans CJK SC")
    assert "Style: Default,Noto Sans CJK SC,64" in knowledge
    assert "Style: Disclaimer,Noto Sans CJK SC,46" in knowledge
    assert "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,第一句字幕" in knowledge
    assert "Dialogue: 0,0:00:07.00,0:00:10.00,Disclaimer" in knowledge
    assert "本内容为知识科普，由 AI 辅助生成" in knowledge

    other = build_ass({**base_draft, "includes_disclaimer": False}, font_name="Noto Sans CJK SC")
    assert ",Disclaimer,," not in other
    assert "本内容为知识科普" not in other
