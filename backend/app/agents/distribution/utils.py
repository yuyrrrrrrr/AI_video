"""宣发 agent 本地工具：成片上下文读取、物料归一化、落库（按 (export_id, platform) 覆盖并重置状态）。"""

from typing import Any

from psycopg.types.json import Jsonb

from app.agents.distribution.state import PLATFORMS
from app.db.connection import open_connection

POST_COLUMNS = (
    "id, export_id, platform, title, body, hashtags, cover_suggestion, schedule_suggestion, "
    "status, published_url, failure_reason, generated_at, published_at, updated_at"
)


def post_row_to_dict(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "export_id": str(row["export_id"]),
        "platform": row["platform"],
        "title": row["title"],
        "body": row["body"],
        "hashtags": list(row["hashtags"] or []),
        "cover_suggestion": row["cover_suggestion"],
        "schedule_suggestion": row["schedule_suggestion"],
        "status": row["status"],
        "published_url": row["published_url"],
        "failure_reason": row["failure_reason"],
        "generated_at": row["generated_at"],
        "published_at": row["published_at"],
        "updated_at": row["updated_at"],
    }


def load_export_context(export_id) -> dict[str, Any] | None:
    """读取成片（导出记录）+ 草稿字幕 / 分类 / 口播脚本，作为宣发物料生成上下文。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT e.id, e.status, e.project_id, e.draft_id, e.output_path, p.name AS project_name "
            "FROM exports e JOIN projects p ON p.id = e.project_id WHERE e.id = %s",
            (str(export_id),),
        )
        row = cur.fetchone()
        if row is None:
            return None
        draft_id = str(row["draft_id"])
        cur.execute(
            "SELECT title, content_category, target_duration_seconds FROM drafts WHERE id = %s",
            (draft_id,),
        )
        draft = cur.fetchone() or {}
        cur.execute(
            "SELECT text FROM draft_subtitles WHERE draft_id = %s ORDER BY order_index",
            (draft_id,),
        )
        subtitles = [item["text"] for item in cur.fetchall()]
        cur.execute(
            "SELECT content FROM scripts WHERE project_id = %s ORDER BY updated_at DESC LIMIT 1",
            (str(row["project_id"]),),
        )
        script_row = cur.fetchone()
        cur.execute(
            "SELECT COALESCE(SUM(source_end_seconds - source_start_seconds), 0) AS duration "
            "FROM draft_segments WHERE draft_id = %s",
            (draft_id,),
        )
        duration = float(cur.fetchone()["duration"] or 0)
    return {
        "export_id": str(row["id"]),
        "export_status": row["status"],
        "project_id": str(row["project_id"]),
        "draft_id": draft_id,
        "project_name": row["project_name"],
        "draft_title": draft.get("title"),
        "content_category": draft.get("content_category"),
        "subtitles": subtitles,
        "script": script_row["content"] if script_row else None,
        "duration_seconds": round(duration, 3),
    }


def normalize_posts(raw_posts: Any, export_id) -> list[dict[str, Any]] | None:
    """校验并归一化三平台物料：平台必须齐全（douyin / xiaohongshu / shipinhao）且标题 / 正文非空。"""
    if not isinstance(raw_posts, list):
        return None
    by_platform: dict[str, dict[str, Any]] = {}
    for item in raw_posts:
        if not isinstance(item, dict):
            continue
        platform = item.get("platform")
        if platform not in PLATFORMS or platform in by_platform:
            continue
        title = str(item.get("title") or "").strip()
        body = str(item.get("body") or "").strip()
        if not title or not body:
            continue
        raw_tags = item.get("hashtags")
        if not isinstance(raw_tags, list):
            raw_tags = []
        hashtags = [str(tag).strip() for tag in raw_tags if str(tag).strip()]
        by_platform[platform] = {
            "export_id": str(export_id),
            "platform": platform,
            "title": title,
            "body": body,
            "hashtags": hashtags,
            "cover_suggestion": str(item.get("cover_suggestion") or "").strip() or None,
            "schedule_suggestion": str(item.get("schedule_suggestion") or "").strip() or None,
        }
    if set(by_platform) != set(PLATFORMS):
        return None
    return [by_platform[platform] for platform in PLATFORMS]


def save_posts(export_id, posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 (export_id, platform) 写入 / 覆盖物料：状态重置 pending，清空 published_url 与 failure_reason，记录行保留。"""
    saved: list[dict[str, Any]] = []
    with open_connection() as conn, conn.cursor() as cur:
        for post in posts:
            cur.execute(
                """
                INSERT INTO distribution_posts (
                    export_id, platform, title, body, hashtags, cover_suggestion,
                    schedule_suggestion, status, generated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', now())
                ON CONFLICT (export_id, platform) DO UPDATE SET
                    title = EXCLUDED.title,
                    body = EXCLUDED.body,
                    hashtags = EXCLUDED.hashtags,
                    cover_suggestion = EXCLUDED.cover_suggestion,
                    schedule_suggestion = EXCLUDED.schedule_suggestion,
                    status = 'pending',
                    published_url = NULL,
                    failure_reason = NULL,
                    generated_at = now(),
                    published_at = NULL,
                    updated_at = now()
                RETURNING id, export_id, platform, title, body, hashtags, cover_suggestion,
                          schedule_suggestion, status, published_url, failure_reason,
                          generated_at, published_at, updated_at
                """,
                (
                    str(export_id),
                    post["platform"],
                    post["title"],
                    post["body"],
                    Jsonb(post["hashtags"]),
                    post.get("cover_suggestion"),
                    post.get("schedule_suggestion"),
                ),
            )
            saved.append(post_row_to_dict(cur.fetchone()))
    return saved


def list_post_rows(export_id) -> list[dict[str, Any]]:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {POST_COLUMNS} FROM distribution_posts WHERE export_id = %s",
            (str(export_id),),
        )
        rows = [post_row_to_dict(row) for row in cur.fetchall()]
    order = {platform: index for index, platform in enumerate(PLATFORMS)}
    rows.sort(key=lambda item: order.get(item["platform"], 99))
    return rows
