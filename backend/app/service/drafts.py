"""剪辑草稿应用服务（ticket 07）：生成任务入队、草稿列表与详情读取。"""

from app.agents.director import utils as director_utils
from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import projects as project_service
from app.service import tasks

DRAFT_COLUMNS = (
    "id, project_id, title, target_duration_seconds, content_category, category_source, "
    "includes_disclaimer, created_at, updated_at"
)


def _draft_dict(cur, row: dict) -> dict:
    draft = {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]),
        "title": row["title"],
        "target_duration_seconds": int(row["target_duration_seconds"]),
        "content_category": row["content_category"],
        "category_source": row["category_source"],
        "includes_disclaimer": bool(row["includes_disclaimer"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    cur.execute(
        "SELECT id, clip_id, order_index, source_start_seconds, source_end_seconds "
        "FROM draft_segments WHERE draft_id = %s ORDER BY order_index",
        (draft["id"],),
    )
    segments = [
        {
            "id": int(item["id"]),
            "clip_id": str(item["clip_id"]),
            "order_index": int(item["order_index"]),
            "source_start_seconds": float(item["source_start_seconds"]),
            "source_end_seconds": float(item["source_end_seconds"]),
        }
        for item in cur.fetchall()
    ]
    cur.execute(
        "SELECT id, order_index, start_seconds, end_seconds, text FROM draft_subtitles "
        "WHERE draft_id = %s ORDER BY order_index",
        (draft["id"],),
    )
    subtitles = [
        {
            "id": int(item["id"]),
            "order_index": int(item["order_index"]),
            "start_seconds": float(item["start_seconds"]),
            "end_seconds": float(item["end_seconds"]),
            "text": item["text"],
        }
        for item in cur.fetchall()
    ]
    draft["segments"] = segments
    draft["subtitles"] = subtitles
    draft["total_duration_seconds"] = round(
        sum(
            segment["source_end_seconds"] - segment["source_start_seconds"]
            for segment in segments
        ),
        3,
    )
    return draft


def list_drafts(project_id) -> list[dict]:
    project_service.require_project(project_id)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {DRAFT_COLUMNS} FROM drafts WHERE project_id = %s "
            "ORDER BY created_at, title, id",
            (str(project_id),),
        )
        return [_draft_dict(cur, row) for row in cur.fetchall()]


def get_draft(draft_id) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {DRAFT_COLUMNS} FROM drafts WHERE id = %s", (str(draft_id),))
        row = cur.fetchone()
        if row is None:
            raise AppError("draft_not_found", "草稿不存在", 404)
        return _draft_dict(cur, row)


def request_draft_generation(
    project_id,
    *,
    target_duration_seconds: int = 30,
    candidate_count: int = 3,
    topic_id: str | None = None,
) -> dict:
    """校验参数并为编导 agent 排一个 generate_drafts 任务（重新生成同样走这里）。"""
    if target_duration_seconds not in (15, 30, 60):
        raise AppError("invalid_target_duration", "目标时长只能是 15 / 30 / 60 秒", 400)
    if not (1 <= candidate_count <= 10):
        raise AppError("invalid_candidate_count", "候选数需在 1–10 之间", 400)
    project_service.require_project(project_id)

    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) AS n FROM clip_highlights ch "
            "JOIN source_clips sc ON sc.id = ch.clip_id "
            "WHERE sc.project_id = %s AND sc.status = 'ready'",
            (str(project_id),),
        )
        if cur.fetchone()["n"] == 0:
            raise AppError(
                "no_analysis_available",
                "项目还没有可用的视频分析结果（高光选段），请先完成素材分析",
                400,
            )
        cur.execute(
            "SELECT id FROM jobs WHERE project_id = %s AND kind = 'generate_drafts' "
            "AND status IN ('pending', 'running') LIMIT 1",
            (str(project_id),),
        )
        if cur.fetchone() is not None:
            raise AppError("draft_generation_in_progress", "草稿正在生成中，请稍后再试", 409)

    if topic_id:
        if director_utils.get_topic(topic_id, project_id) is None:
            raise AppError("topic_not_found", "选题不存在或不属于该项目", 404)

    job_id = tasks.enqueue_job(
        kind="generate_drafts",
        payload={
            "project_id": str(project_id),
            "target_duration_seconds": int(target_duration_seconds),
            "candidate_count": int(candidate_count),
            "topic_id": str(topic_id) if topic_id else None,
        },
        project_id=str(project_id),
        dedupe_key=f"generate_drafts:{project_id}",
    )
    return {"job_id": job_id, "status": "pending"}
