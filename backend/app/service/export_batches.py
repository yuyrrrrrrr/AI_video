"""批量导出 zip（ticket 11）：创建批次、逐条渲染、打包 zip、状态与部分失败报告、失败重试。"""

import zipfile
from pathlib import Path

from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import drafts as draft_service
from app.service import exports as export_service
from app.service import projects as project_service
from app.service import storage
from app.service import tasks

BATCH_COLUMNS = "id, project_id, status, zip_path, error_message, created_at, finished_at"


def _batch_dict(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]),
        "status": row["status"],
        "zip_path": row["zip_path"],
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
    }


def _batch_items(batch_id) -> list[dict]:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT e.id, e.project_id, e.draft_id, e.batch_id, e.status, e.progress, "
            "e.output_path, e.error_message, e.created_at, e.finished_at, d.title AS draft_title "
            "FROM exports e JOIN drafts d ON d.id = e.draft_id "
            "WHERE e.batch_id = %s ORDER BY e.created_at, e.id",
            (str(batch_id),),
        )
        rows = cur.fetchall()
    items: list[dict] = []
    for row in rows:
        item = export_service._export_dict(row)
        item["draft_title"] = row.get("draft_title")
        items.append(item)
    return items


def _detail(batch_row: dict) -> dict:
    batch = _batch_dict(batch_row)
    items = _batch_items(batch["id"])
    total = len(items)
    counts = {"succeeded": 0, "failed": 0, "pending": 0, "running": 0}
    for item in items:
        if item["status"] in counts:
            counts[item["status"]] += 1
    progress = int(round(sum(item["progress"] for item in items) / total)) if total else 0
    batch["progress"] = progress
    batch["zip_available"] = bool(batch["zip_path"]) and storage.resolve(batch["zip_path"]).exists()
    batch["summary"] = {"total": total, **counts}
    batch["items"] = items
    return batch


def get_batch(batch_id) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {BATCH_COLUMNS} FROM export_batches WHERE id = %s", (str(batch_id),))
        row = cur.fetchone()
    if row is None:
        raise AppError("batch_not_found", "导出批次不存在", 404)
    return _detail(row)


def list_batches(project_id) -> list[dict]:
    project_service.require_project(project_id)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {BATCH_COLUMNS} FROM export_batches WHERE project_id = %s "
            "ORDER BY created_at DESC, id DESC",
            (str(project_id),),
        )
        rows = cur.fetchall()
    return [_detail(row) for row in rows]


def create_batch(project_id, draft_ids: list[str]) -> dict:
    """多选草稿创建导出批次：每条草稿先过合规与素材就绪校验，再排 batch_export 任务。"""
    project_service.require_project(project_id)
    unique_ids: list[str] = []
    for draft_id in draft_ids:
        value = str(draft_id)
        if value not in unique_ids:
            unique_ids.append(value)
    if not unique_ids:
        raise AppError("validation_error", "请至少选择一个草稿", 422)

    drafts: list[dict] = []
    for draft_id in unique_ids:
        draft = draft_service.get_draft(draft_id)  # 不存在时 404
        if str(draft["project_id"]) != str(project_id):
            raise AppError("draft_not_found", "草稿不存在", 404)
        export_service._ensure_exportable(draft_id)  # 合规未确认 / 素材未就绪时抛明确业务错误
        drafts.append(draft)

    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO export_batches (project_id, status) VALUES (%s, 'pending') "
            f"RETURNING {BATCH_COLUMNS}",
            (str(project_id),),
        )
        batch_row = cur.fetchone()
        batch_id = str(batch_row["id"])
        for draft in drafts:
            cur.execute(
                "INSERT INTO exports (project_id, draft_id, batch_id, status, progress) "
                "VALUES (%s, %s, %s, 'pending', 0)",
                (str(project_id), draft["id"], batch_id),
            )

    tasks.enqueue_job(
        kind="batch_export",
        payload={"batch_id": batch_id, "project_id": str(project_id)},
        project_id=str(project_id),
        dedupe_key=f"batch_export:{batch_id}",
    )
    return get_batch(batch_id)


def retry_batch(batch_id) -> dict:
    """失败批次重试：仅重排失败的导出（成功的不重复渲染），重新校验合规与素材后重建 zip。"""
    batch = get_batch(batch_id)
    if batch["status"] != "failed":
        raise AppError("batch_not_failed", "只有失败的导出批次可以重试", 409)
    failed_items = [item for item in batch["items"] if item["status"] == "failed"]
    for item in failed_items:
        export_service._ensure_exportable(item["draft_id"])
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE exports SET status = 'pending', progress = 0, output_path = NULL, "
            "error_message = NULL, finished_at = NULL WHERE batch_id = %s AND status = 'failed'",
            (str(batch_id),),
        )
        cur.execute(
            "UPDATE export_batches SET status = 'pending', zip_path = NULL, error_message = NULL, "
            f"finished_at = NULL WHERE id = %s RETURNING {BATCH_COLUMNS}",
            (str(batch_id),),
        )
        batch_row = cur.fetchone()
    tasks.enqueue_job(
        kind="batch_export",
        payload={"batch_id": str(batch_id), "project_id": batch["project_id"]},
        project_id=batch["project_id"],
        dedupe_key=f"batch_export:{batch_id}",
    )
    return get_batch(batch_row["id"])


def build_zip(batch_id, succeeded_items: list[dict]) -> str:
    """把成功的成片打包为 zip，返回相对 storage_root 的路径。"""
    rel_path = f"exports/batches/{batch_id}/batch.zip"
    abs_path = storage.resolve(rel_path)
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(abs_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, item in enumerate(succeeded_items):
            source = storage.resolve(item["output_path"])
            if not source.exists():
                continue
            title = str(item.get("draft_title") or f"draft-{index + 1}")
            safe_title = title.replace("/", "_").replace("\\", "_").strip() or f"draft-{index + 1}"
            archive.write(source, arcname=f"{index + 1:02d}_{safe_title}.mp4")
    return rel_path


def batch_zip_file(batch: dict) -> Path:
    if not batch["zip_path"]:
        raise AppError("batch_zip_not_ready", "批次尚未生成 zip，无法下载", 409)
    path = storage.resolve(batch["zip_path"])
    if not path.exists():
        raise AppError("batch_zip_not_ready", "批次 zip 文件不存在", 404)
    return path


def mark_batch_running(batch_id) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE export_batches SET status = 'running' WHERE id = %s", (str(batch_id),)
        )


def mark_batch_finished(
    batch_id, status: str, *, zip_path: str | None = None, error_message: str | None = None
) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE export_batches SET status = %s, zip_path = %s, error_message = %s, "
            "finished_at = now() WHERE id = %s",
            (status, zip_path, error_message, str(batch_id)),
        )
