import io
import shutil
import zipfile
from uuid import uuid4

import pytest

from app.tests.test_export import (
    create_project,
    drain_kinds,
    insert_draft,
    upload_ready,
)


def _seed_two_drafts(client, sample_videos, app_env):
    project_id = create_project(client)
    clip = upload_ready(client, project_id, sample_videos["portrait_20s.mp4"]())
    draft_a = insert_draft(
        project_id,
        segments=[(clip["id"], 0.0, 1.5)],
        subtitles=[(0.2, 1.2, "欢迎到店参观")],
        category="店面宣传",
    )
    draft_b = insert_draft(
        project_id,
        segments=[(clip["id"], 2.0, 3.0)],
        subtitles=[(0.1, 0.8, "今天介绍艾灸")],
        category="知识科普",
    )
    return project_id, clip, draft_a, draft_b


def test_batch_export_renders_all_drafts_into_zip(client, app_env, sample_videos):
    project_id, _, draft_a, draft_b = _seed_two_drafts(client, sample_videos, app_env)

    created = client.post(
        f"/api/v1/projects/{project_id}/export-batches",
        json={"draft_ids": [draft_a, draft_b, draft_a]},  # 重复草稿自动去重
    )
    assert created.status_code == 202, created.text
    batch = created.json()
    batch_id = batch["id"]
    assert batch["status"] == "pending"
    assert batch["progress"] == 0
    assert batch["summary"] == {"total": 2, "succeeded": 0, "failed": 0, "pending": 2, "running": 0}
    assert sorted(item["draft_id"] for item in batch["items"]) == sorted([draft_a, draft_b])
    assert batch["zip_available"] is False

    before = client.get(f"/api/v1/export-batches/{batch_id}/download")
    assert before.status_code == 409
    assert before.json()["error"]["code"] == "batch_zip_not_ready"

    assert drain_kinds(kinds=["batch_export"]) == 1

    done = client.get(f"/api/v1/export-batches/{batch_id}").json()
    assert done["status"] == "succeeded", done
    assert done["progress"] == 100
    assert done["error_message"] is None
    assert done["finished_at"] is not None
    assert done["summary"] == {"total": 2, "succeeded": 2, "failed": 0, "pending": 0, "running": 0}
    assert done["zip_available"] is True
    assert done["zip_path"] == f"exports/batches/{batch_id}/batch.zip"
    assert all(item["status"] == "succeeded" for item in done["items"])
    assert all(item["output_path"].endswith("final.mp4") for item in done["items"])

    download = client.get(f"/api/v1/export-batches/{batch_id}/download")
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        names = sorted(archive.namelist())
        assert len(names) == 2
        assert all(name.endswith(".mp4") for name in names)
        for name in names:
            data = archive.read(name)
            assert len(data) > 10_000
            assert b"ftyp" in data[:64], "zip 内应为 MP4 成片"

    listed = client.get(f"/api/v1/projects/{project_id}/export-batches").json()
    assert [item["id"] for item in listed] == [batch_id]

    not_failed = client.post(f"/api/v1/export-batches/{batch_id}/retry")
    assert not_failed.status_code == 409
    assert not_failed.json()["error"]["code"] == "batch_not_failed"


def test_batch_partial_failure_report_zip_and_retry(client, app_env, sample_videos):
    project_id = create_project(client)
    clip_a = upload_ready(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_b = upload_ready(client, project_id, sample_videos["landscape_20s.mov"]())
    draft_a = insert_draft(
        project_id,
        segments=[(clip_a["id"], 0.0, 1.5)],
        subtitles=[(0.2, 1.2, "欢迎到店参观")],
        category="店面宣传",
    )
    draft_b = insert_draft(
        project_id,
        segments=[(clip_b["id"], 0.0, 1.5)],
        subtitles=[(0.2, 1.2, "门店环境介绍")],
        category="店面宣传",
    )

    created = client.post(
        f"/api/v1/projects/{project_id}/export-batches",
        json={"draft_ids": [draft_a, draft_b]},
    )
    assert created.status_code == 202, created.text
    batch_id = created.json()["id"]

    working_b = app_env / "projects" / project_id / "clips" / clip_b["id"] / "working.mp4"
    backup_b = app_env.parent / "working_b_backup.mp4"
    shutil.copyfile(working_b, backup_b)
    working_b.unlink()  # 让草稿 B 渲染失败

    assert drain_kinds(kinds=["batch_export"]) == 1
    partial = client.get(f"/api/v1/export-batches/{batch_id}").json()
    assert partial["status"] == "failed"
    assert partial["error_message"] and "1 条导出失败" in partial["error_message"]
    assert partial["summary"] == {"total": 2, "succeeded": 1, "failed": 1, "pending": 0, "running": 0}
    assert partial["zip_available"] is True, "部分失败时仍应提供成功成片的 zip"
    failed_items = [item for item in partial["items"] if item["status"] == "failed"]
    assert len(failed_items) == 1
    assert failed_items[0]["draft_id"] == draft_b
    assert failed_items[0]["error_message"]

    partial_zip = client.get(f"/api/v1/export-batches/{batch_id}/download")
    assert partial_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(partial_zip.content)) as archive:
        assert len(archive.namelist()) == 1

    # 修复素材后重试：只重排失败的导出，成功的那条不重复渲染
    succeeded_output = next(
        item["output_path"] for item in partial["items"] if item["status"] == "succeeded"
    )
    shutil.copyfile(backup_b, working_b)
    retried = client.post(f"/api/v1/export-batches/{batch_id}/retry")
    assert retried.status_code == 200, retried.text
    retry_body = retried.json()
    assert retry_body["status"] == "pending"
    assert retry_body["zip_path"] is None
    statuses = {item["draft_id"]: item["status"] for item in retry_body["items"]}
    assert statuses == {draft_a: "succeeded", draft_b: "pending"}

    assert drain_kinds(kinds=["batch_export"]) == 1
    final = client.get(f"/api/v1/export-batches/{batch_id}").json()
    assert final["status"] == "succeeded", final
    assert final["summary"] == {"total": 2, "succeeded": 2, "failed": 0, "pending": 0, "running": 0}
    assert final["zip_available"] is True
    final_item_a = next(item for item in final["items"] if item["draft_id"] == draft_a)
    assert final_item_a["output_path"] == succeeded_output

    final_zip = client.get(f"/api/v1/export-batches/{batch_id}/download")
    with zipfile.ZipFile(io.BytesIO(final_zip.content)) as archive:
        assert len(archive.namelist()) == 2


def test_batch_export_validation_and_not_found_cases(client, app_env, sample_videos, monkeypatch):
    project_id, _, draft_a, draft_b = _seed_two_drafts(client, sample_videos, app_env)

    empty = client.post(
        f"/api/v1/projects/{project_id}/export-batches", json={"draft_ids": []}
    )
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "validation_error"

    assert (
        client.post(
            f"/api/v1/projects/{uuid4()}/export-batches", json={"draft_ids": [draft_a]}
        ).status_code
        == 404
    )
    unknown_draft = client.post(
        f"/api/v1/projects/{project_id}/export-batches", json={"draft_ids": [str(uuid4())]}
    )
    assert unknown_draft.status_code == 404
    assert unknown_draft.json()["error"]["code"] == "draft_not_found"

    other = create_project(client)
    foreign = client.post(
        f"/api/v1/projects/{other}/export-batches", json={"draft_ids": [draft_a]}
    )
    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "draft_not_found"

    # 草稿含未确认的违禁词命中：拒绝创建批次并给出明确错误
    bad_draft = insert_draft(
        project_id,
        segments=[(client.get(f"/api/v1/drafts/{draft_a}").json()["segments"][0]["clip_id"], 0.0, 1.2)],
        subtitles=[(0.1, 1.0, "可以根治失眠")],
        category="店面宣传",
    )
    blocked = client.post(
        f"/api/v1/projects/{project_id}/export-batches", json={"draft_ids": [bad_draft]}
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "compliance_not_acknowledged"
    assert "确认" in blocked.json()["error"]["message"]
    assert client.get(f"/api/v1/projects/{project_id}/export-batches").json() == []

    assert client.get(f"/api/v1/export-batches/{uuid4()}").status_code == 404
    assert client.post(f"/api/v1/export-batches/{uuid4()}/retry").status_code == 404
    assert client.get(f"/api/v1/export-batches/{uuid4()}/download").status_code == 404
    assert client.get(f"/api/v1/projects/{uuid4()}/export-batches").status_code == 404
