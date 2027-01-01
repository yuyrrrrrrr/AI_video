"""剪辑草稿应用服务（ticket 07）：生成任务入队、草稿列表与详情读取。"""

from app.agents.director import utils as director_utils
from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import projects as project_service
from app.service import tasks

DRAFT_COLUMNS = (
    "id, project_id, title, target_duration_seconds, content_category, category_source, "
    "includes_disclaimer, compliance_acknowledged_at, created_at, updated_at"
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
        "compliance_acknowledged_at": row.get("compliance_acknowledged_at"),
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
        "SELECT id, order_index, start_seconds, end_seconds, text, source_clip_id, "
        "source_line_index, source_start_seconds, source_end_seconds FROM draft_subtitles "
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
            "clip_id": str(item["source_clip_id"]) if item["source_clip_id"] else None,
            "line_index": item["source_line_index"],
            "source_start_seconds": (
                float(item["source_start_seconds"])
                if item["source_start_seconds"] is not None
                else None
            ),
            "source_end_seconds": (
                float(item["source_end_seconds"])
                if item["source_end_seconds"] is not None
                else None
            ),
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


# ── 草稿编辑器人工微调（ticket 08） ──

MIN_SEGMENT_SECONDS = 0.5
MIN_SUBTITLE_SECONDS = 0.2
ORDER_SHIFT = 100000


def _require_draft_row(cur, draft_id) -> dict:
    cur.execute(
        f"SELECT {DRAFT_COLUMNS} FROM drafts WHERE id = %s FOR UPDATE", (str(draft_id),)
    )
    row = cur.fetchone()
    if row is None:
        raise AppError("draft_not_found", "草稿不存在", 404)
    return row


def _fetch_draft(cur, draft_id) -> dict:
    cur.execute(f"SELECT {DRAFT_COLUMNS} FROM drafts WHERE id = %s", (str(draft_id),))
    return _draft_dict(cur, cur.fetchone())


def _validate_segment_bounds(cur, project_id, clip_id, start_seconds, end_seconds) -> None:
    try:
        start = float(start_seconds)
        end = float(end_seconds)
    except (TypeError, ValueError):
        raise AppError("invalid_segment", "选段起止时间必须是数字", 400)
    if start < 0 or end <= start or end - start < MIN_SEGMENT_SECONDS:
        raise AppError(
            "invalid_segment",
            f"选段起止时间必须在素材时长范围内，且起始时间小于结束时间（最短 {MIN_SEGMENT_SECONDS} 秒）",
            400,
        )
    cur.execute(
        "SELECT id, project_id, status, duration_seconds FROM source_clips WHERE id = %s",
        (str(clip_id),),
    )
    clip = cur.fetchone()
    if clip is None or str(clip["project_id"]) != str(project_id):
        raise AppError("clip_not_found", "素材不存在或不属于该草稿所在项目", 404)
    if clip["status"] != "ready":
        raise AppError("clip_not_ready", "素材尚未就绪，不能加入草稿", 409)
    duration = float(clip["duration_seconds"] or 0)
    if end > duration + 0.001:
        raise AppError(
            "invalid_segment",
            f"选段结束时间超出素材时长（素材时长 {duration:.1f} 秒）",
            400,
        )


def _recompute_draft(cur, draft_id) -> None:
    """任意改动后重算草稿时间轴：按选段重建字幕（保留人工编辑文本）、聚合分类、更新提示语标志。"""
    from app.service.clips import CONTENT_CATEGORIES

    draft_id = str(draft_id)
    cur.execute(
        "SELECT content_category, category_source FROM drafts WHERE id = %s", (draft_id,)
    )
    current_draft = cur.fetchone()
    cur.execute(
        "SELECT id, clip_id, order_index, source_start_seconds, source_end_seconds "
        "FROM draft_segments WHERE draft_id = %s ORDER BY order_index, id",
        (draft_id,),
    )
    segments = cur.fetchall()

    # 人工编辑过的字幕文本（按来源血缘保留）
    cur.execute(
        "SELECT source_clip_id, source_line_index, text FROM draft_subtitles "
        "WHERE draft_id = %s AND source_clip_id IS NOT NULL AND source_line_index IS NOT NULL",
        (draft_id,),
    )
    edited_text = {
        (str(row["source_clip_id"]), int(row["source_line_index"])): row["text"]
        for row in cur.fetchall()
    }

    clip_ids = sorted({str(segment["clip_id"]) for segment in segments})
    lines_by_clip: dict[str, list[dict]] = {}
    clip_info: dict[str, dict] = {}
    if clip_ids:
        cur.execute(
            "SELECT id, content_category, content_category_source, duration_seconds "
            "FROM source_clips WHERE id = ANY(%s)",
            (clip_ids,),
        )
        for row in cur.fetchall():
            clip_info[str(row["id"])] = row
        cur.execute(
            "SELECT clip_id, line_index, start_seconds, end_seconds, text FROM transcript_lines "
            "WHERE clip_id = ANY(%s) ORDER BY line_index",
            (clip_ids,),
        )
        for row in cur.fetchall():
            lines_by_clip.setdefault(str(row["clip_id"]), []).append(row)

    subtitles: list[dict] = []
    offset = 0.0
    for segment in segments:
        clip_id = str(segment["clip_id"])
        start = float(segment["source_start_seconds"])
        end = float(segment["source_end_seconds"])
        for line in lines_by_clip.get(clip_id, []):
            inter_start = max(float(line["start_seconds"]), start)
            inter_end = min(float(line["end_seconds"]), end)
            if inter_end - inter_start < MIN_SUBTITLE_SECONDS:
                continue
            text = edited_text.get((clip_id, int(line["line_index"])), line["text"])
            subtitles.append(
                {
                    "start_seconds": round(offset + inter_start - start, 3),
                    "end_seconds": round(offset + inter_end - start, 3),
                    "text": text,
                    "clip_id": clip_id,
                    "line_index": int(line["line_index"]),
                    "source_start_seconds": round(inter_start, 3),
                    "source_end_seconds": round(inter_end, 3),
                }
            )
        offset += end - start
    subtitles.sort(key=lambda item: (item["start_seconds"], item["end_seconds"]))

    cur.execute("DELETE FROM draft_subtitles WHERE draft_id = %s", (draft_id,))
    for order_index, subtitle in enumerate(subtitles):
        cur.execute(
            "INSERT INTO draft_subtitles (draft_id, order_index, start_seconds, end_seconds, text, "
            "source_clip_id, source_line_index, source_start_seconds, source_end_seconds) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                draft_id,
                order_index,
                subtitle["start_seconds"],
                subtitle["end_seconds"],
                subtitle["text"],
                subtitle["clip_id"],
                subtitle["line_index"],
                subtitle["source_start_seconds"],
                subtitle["source_end_seconds"],
            ),
        )

    # 内容分类按选段总时长占比重新聚合；平票保守取「知识科普」
    durations: dict[str, float] = {}
    sources: dict[str, set[str]] = {}
    for segment in segments:
        info = clip_info.get(str(segment["clip_id"]), {})
        category = (
            info.get("content_category")
            if info.get("content_category") in CONTENT_CATEGORIES
            else "知识科普"
        )
        durations[category] = durations.get(category, 0.0) + (
            float(segment["source_end_seconds"]) - float(segment["source_start_seconds"])
        )
        sources.setdefault(category, set()).add(info.get("content_category_source") or "fallback")

    if durations:
        max_duration = max(durations.values())
        winners = sorted(
            category
            for category, duration in durations.items()
            if abs(duration - max_duration) < 1e-9
        )
        content_category = winners[0] if len(winners) == 1 else "知识科普"
        category_sources = sources.get(content_category, set())
        if not category_sources:
            category_source = "fallback"
        elif category_sources == {"manual"}:
            category_source = "manual"
        elif "fallback" in category_sources:
            category_source = "fallback"
        else:
            category_source = "llm"
    else:
        content_category, category_source = None, None

    # 草稿层手动分类（manual）不被选段改动覆盖
    if (
        current_draft is not None
        and current_draft["category_source"] == "manual"
        and current_draft["content_category"] in CONTENT_CATEGORIES
    ):
        content_category = current_draft["content_category"]
        category_source = "manual"

    cur.execute(
        "UPDATE drafts SET content_category = %s, category_source = %s, "
        "includes_disclaimer = %s, compliance_acknowledged_at = NULL, updated_at = now() "
        "WHERE id = %s",
        (
            content_category,
            category_source,
            content_category == "知识科普",
            draft_id,
        ),
    )


def update_draft_segment(
    draft_id,
    segment_id: int,
    *,
    source_start_seconds: float | None = None,
    source_end_seconds: float | None = None,
) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        draft = _require_draft_row(cur, draft_id)
        cur.execute(
            "SELECT id, clip_id, source_start_seconds, source_end_seconds FROM draft_segments "
            "WHERE id = %s AND draft_id = %s FOR UPDATE",
            (int(segment_id), str(draft_id)),
        )
        segment = cur.fetchone()
        if segment is None:
            raise AppError("segment_not_found", "选段不存在", 404)
        new_start = (
            float(segment["source_start_seconds"])
            if source_start_seconds is None
            else float(source_start_seconds)
        )
        new_end = (
            float(segment["source_end_seconds"])
            if source_end_seconds is None
            else float(source_end_seconds)
        )
        _validate_segment_bounds(cur, draft["project_id"], segment["clip_id"], new_start, new_end)
        cur.execute(
            "UPDATE draft_segments SET source_start_seconds = %s, source_end_seconds = %s "
            "WHERE id = %s",
            (round(new_start, 3), round(new_end, 3), int(segment_id)),
        )
        _recompute_draft(cur, draft_id)
        return _fetch_draft(cur, draft_id)


def add_draft_segment(
    draft_id,
    *,
    clip_id,
    source_start_seconds: float,
    source_end_seconds: float,
    position_index: int | None = None,
) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        draft = _require_draft_row(cur, draft_id)
        _validate_segment_bounds(
            cur, draft["project_id"], clip_id, source_start_seconds, source_end_seconds
        )
        cur.execute(
            "SELECT id, order_index FROM draft_segments WHERE draft_id = %s "
            "ORDER BY order_index, id FOR UPDATE",
            (str(draft_id),),
        )
        segments = cur.fetchall()
        if position_index is None:
            position = len(segments)
        else:
            position = int(position_index)
            if position < 0 or position > len(segments):
                raise AppError("invalid_segment_position", "插入位置不合法", 400)
        # 两阶段更新 order_index，避免唯一约束中间态冲突
        cur.execute(
            "UPDATE draft_segments SET order_index = order_index + %s WHERE draft_id = %s",
            (ORDER_SHIFT, str(draft_id)),
        )
        for index, segment in enumerate(segments):
            final_index = index if index < position else index + 1
            cur.execute(
                "UPDATE draft_segments SET order_index = %s WHERE id = %s",
                (final_index, segment["id"]),
            )
        cur.execute(
            "INSERT INTO draft_segments (draft_id, clip_id, order_index, source_start_seconds, "
            "source_end_seconds) VALUES (%s, %s, %s, %s, %s)",
            (
                str(draft_id),
                str(clip_id),
                position,
                round(float(source_start_seconds), 3),
                round(float(source_end_seconds), 3),
            ),
        )
        _recompute_draft(cur, draft_id)
        return _fetch_draft(cur, draft_id)


def delete_draft_segment(draft_id, segment_id: int) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        _require_draft_row(cur, draft_id)
        cur.execute(
            "SELECT id FROM draft_segments WHERE id = %s AND draft_id = %s FOR UPDATE",
            (int(segment_id), str(draft_id)),
        )
        if cur.fetchone() is None:
            raise AppError("segment_not_found", "选段不存在", 404)
        cur.execute(
            "SELECT count(*) AS n FROM draft_segments WHERE draft_id = %s", (str(draft_id),)
        )
        if cur.fetchone()["n"] <= 1:
            raise AppError("draft_requires_segment", "草稿至少需要保留一个选段", 400)
        cur.execute("DELETE FROM draft_segments WHERE id = %s", (int(segment_id),))
        cur.execute(
            "UPDATE draft_segments SET order_index = order_index + %s WHERE draft_id = %s",
            (ORDER_SHIFT, str(draft_id)),
        )
        cur.execute(
            "SELECT id FROM draft_segments WHERE draft_id = %s ORDER BY order_index",
            (str(draft_id),),
        )
        for index, row in enumerate(cur.fetchall()):
            cur.execute(
                "UPDATE draft_segments SET order_index = %s WHERE id = %s", (index, row["id"])
            )
        _recompute_draft(cur, draft_id)
        return _fetch_draft(cur, draft_id)


def reorder_draft_segments(draft_id, segment_ids: list[int]) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        _require_draft_row(cur, draft_id)
        cur.execute(
            "SELECT id FROM draft_segments WHERE draft_id = %s FOR UPDATE", (str(draft_id),)
        )
        existing = {int(row["id"]) for row in cur.fetchall()}
        requested = [int(segment_id) for segment_id in segment_ids]
        if len(requested) != len(existing) or set(requested) != existing:
            raise AppError("invalid_segment_order", "选段顺序不完整或包含未知选段", 400)
        cur.execute(
            "UPDATE draft_segments SET order_index = order_index + %s WHERE draft_id = %s",
            (ORDER_SHIFT, str(draft_id)),
        )
        for index, segment_id in enumerate(requested):
            cur.execute(
                "UPDATE draft_segments SET order_index = %s WHERE id = %s AND draft_id = %s",
                (index, segment_id, str(draft_id)),
            )
        _recompute_draft(cur, draft_id)
        return _fetch_draft(cur, draft_id)


def update_draft_subtitle(draft_id, subtitle_id: int, text: str) -> dict:
    content = (text or "").strip()
    if not content:
        raise AppError("validation_error", "字幕文本不能为空", 422)
    with open_connection() as conn, conn.cursor() as cur:
        _require_draft_row(cur, draft_id)
        cur.execute(
            "UPDATE draft_subtitles SET text = %s WHERE id = %s AND draft_id = %s RETURNING id",
            (content, int(subtitle_id), str(draft_id)),
        )
        if cur.fetchone() is None:
            raise AppError("subtitle_not_found", "字幕不存在", 404)
        cur.execute(
            "UPDATE drafts SET compliance_acknowledged_at = NULL, updated_at = now() "
            "WHERE id = %s",
            (str(draft_id),),
        )
        return _fetch_draft(cur, draft_id)


def update_draft_category(draft_id, category: str) -> dict:
    """草稿层手动修改内容分类（来源 manual），同步科普提示语标志并重置合规确认。"""
    from app.service.clips import CONTENT_CATEGORIES

    category = (category or "").strip()
    if category not in CONTENT_CATEGORIES:
        raise AppError(
            "invalid_category",
            "内容分类必须是：知识科普 / 店面宣传 / 日常活动展示 / 顾客体验",
            400,
        )
    with open_connection() as conn, conn.cursor() as cur:
        _require_draft_row(cur, draft_id)
        cur.execute(
            "UPDATE drafts SET content_category = %s, category_source = 'manual', "
            "includes_disclaimer = %s, compliance_acknowledged_at = NULL, updated_at = now() "
            "WHERE id = %s",
            (category, category == "知识科普", str(draft_id)),
        )
        return _fetch_draft(cur, draft_id)
