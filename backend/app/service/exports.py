"""成片导出应用服务（ticket 10）：导出任务入队 / 查询 / 失败重试 / 状态更新。"""

from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import compliance as compliance_service
from app.service import drafts as draft_service
from app.service import projects as project_service
from app.service import storage
from app.service import tasks

EXPORT_COLUMNS = (
    "id, project_id, draft_id, batch_id, status, progress, output_path, error_message, "
    "created_at, finished_at"
)


def _export_dict(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]),
        "draft_id": str(row["draft_id"]),
        "batch_id": str(row["batch_id"]) if row.get("batch_id") else None,
        "status": row["status"],
        "progress": int(row["progress"]),
        "output_path": row["output_path"],
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
    }


def _ensure_exportable(draft_id) -> dict:
    """导出前强制校验：合规审查（命中需显式确认）与素材就绪状态。"""
    draft = draft_service.get_draft(draft_id)
    compliance = compliance_service.check_draft_compliance(draft_id)
    if not compliance["can_export"]:
        raise AppError(
            "compliance_not_acknowledged",
            "字幕存在违禁词 / 敏感词命中，请先修改字幕或显式确认后再导出",
            409,
            details={"hits": compliance["hits"]},
        )
    if not draft["segments"]:
        raise AppError("draft_empty", "草稿没有选段，无法导出", 400)
    clip_ids = sorted({str(segment["clip_id"]) for segment in draft["segments"]})
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, status, file_path FROM source_clips WHERE id = ANY(%s)", (clip_ids,)
        )
        rows = {str(row["id"]): row for row in cur.fetchall()}
    for clip_id in clip_ids:
        row = rows.get(clip_id)
        if row is None or row["status"] != "ready" or not row["file_path"]:
            raise AppError("clip_not_ready", "草稿包含未就绪素材，无法导出", 409)
    return draft


def get_export(export_id) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {EXPORT_COLUMNS} FROM exports WHERE id = %s", (str(export_id),))
        row = cur.fetchone()
    if row is None:
        raise AppError("export_not_found", "导出记录不存在", 404)
    return _export_dict(row)


def list_exports_for_project(project_id) -> list[dict]:
    project_service.require_project(project_id)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {EXPORT_COLUMNS} FROM exports WHERE project_id = %s "
            "ORDER BY created_at DESC, id DESC",
            (str(project_id),),
        )
        return [_export_dict(row) for row in cur.fetchall()]


def list_exports_for_draft(draft_id) -> list[dict]:
    draft_service.get_draft(draft_id)  # 不存在时 404
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {EXPORT_COLUMNS} FROM exports WHERE draft_id = %s "
            "ORDER BY created_at DESC, id DESC",
            (str(draft_id),),
        )
        return [_export_dict(row) for row in cur.fetchall()]


def request_export(draft_id) -> dict:
    """创建导出记录并排一个 export 任务；合规未确认 / 素材未就绪时拒绝并给出明确业务错误。"""
    draft = _ensure_exportable(draft_id)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM exports WHERE draft_id = %s AND status IN ('pending', 'running') "
            "LIMIT 1",
            (str(draft_id),),
        )
        if cur.fetchone() is not None:
            raise AppError("export_in_progress", "该草稿正在导出中，请稍后再试", 409)
        cur.execute(
            "INSERT INTO exports (project_id, draft_id, status, progress) "
            f"VALUES (%s, %s, 'pending', 0) RETURNING {EXPORT_COLUMNS}",
            (draft["project_id"], str(draft_id)),
        )
        export = _export_dict(cur.fetchone())

    tasks.enqueue_job(
        kind="export",
        payload={
            "export_id": export["id"],
            "draft_id": str(draft_id),
            "project_id": draft["project_id"],
        },
        project_id=draft["project_id"],
        dedupe_key=f"export:{export['id']}",
    )
    return export


def retry_export(export_id) -> dict:
    """导出失败重试：重新校验合规与素材后重置为 pending 并重新入队。"""
    export = get_export(export_id)
    if export["status"] != "failed":
        raise AppError("export_not_failed", "只有失败的导出任务可以重试", 409)
    _ensure_exportable(export["draft_id"])
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE exports SET status = 'pending', progress = 0, output_path = NULL, "
            "error_message = NULL, finished_at = NULL WHERE id = %s RETURNING " + EXPORT_COLUMNS,
            (str(export_id),),
        )
        updated = _export_dict(cur.fetchone())
    tasks.enqueue_job(
        kind="export",
        payload={
            "export_id": updated["id"],
            "draft_id": updated["draft_id"],
            "project_id": updated["project_id"],
        },
        project_id=updated["project_id"],
        dedupe_key=f"export:{updated['id']}",
    )
    return updated


def mark_export_running(export_id) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE exports SET status = 'running', progress = 0 WHERE id = %s",
            (str(export_id),),
        )


def update_export_progress(export_id, progress: int) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE exports SET progress = GREATEST(0, LEAST(100, %s)) WHERE id = %s",
            (int(progress), str(export_id)),
        )


def mark_export_succeeded(export_id, output_path: str) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE exports SET status = 'succeeded', progress = 100, output_path = %s, "
            "error_message = NULL, finished_at = now() WHERE id = %s",
            (output_path, str(export_id)),
        )


def mark_export_failed(export_id, error_message: str) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE exports SET status = 'failed', error_message = %s, finished_at = now() "
            "WHERE id = %s",
            (error_message[:1000], str(export_id)),
        )


def export_output_file(export: dict):
    """成功导出的成片文件绝对路径；未完成时抛 409，文件缺失时 404。"""
    if export["status"] != "succeeded" or not export["output_path"]:
        raise AppError("export_not_ready", "成片尚未导出完成，无法下载", 409)
    path = storage.resolve(export["output_path"])
    if not path.exists():
        raise AppError("export_file_missing", "成片文件不存在", 404)
    return path
