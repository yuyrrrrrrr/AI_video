"""点子王 agent 本地工具：素材分析摘要、选题归一化、落库。"""

from typing import Any

from app.agents.ideation.state import CATEGORIES
from app.db.connection import open_connection


def load_material_context(project_id) -> list[dict[str, Any]]:
    """读取项目已有素材分析摘要（内容分类 + 字幕摘要），供点子王参考；没有素材时返回空列表。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, original_filename, content_category, analysis_status FROM source_clips "
            "WHERE project_id = %s ORDER BY created_at, id",
            (str(project_id),),
        )
        clips = cur.fetchall()
        context: list[dict[str, Any]] = []
        for clip in clips:
            clip_id = str(clip["id"])
            cur.execute(
                "SELECT text FROM transcript_lines WHERE clip_id = %s ORDER BY line_index LIMIT 6",
                (clip_id,),
            )
            transcript = "".join(row["text"] for row in cur.fetchall())[:200]
            cur.execute(
                "SELECT start_seconds, end_seconds, score, reason FROM clip_highlights "
                "WHERE clip_id = %s ORDER BY score DESC, start_seconds LIMIT 3",
                (clip_id,),
            )
            highlights = [
                {
                    "start_seconds": float(row["start_seconds"]),
                    "end_seconds": float(row["end_seconds"]),
                    "score": float(row["score"]),
                    "reason": row["reason"],
                }
                for row in cur.fetchall()
            ]
            context.append(
                {
                    "clip_id": clip_id,
                    "filename": clip["original_filename"],
                    "category": clip["content_category"],
                    "analysis_status": clip["analysis_status"],
                    "transcript_summary": transcript,
                    "highlights": highlights,
                }
            )
    return context


def format_material_context(material_context: list[dict[str, Any]]) -> str:
    if not material_context:
        return "（项目尚未上传或分析素材）"
    lines = []
    for item in material_context:
        parts = [f"素材 {item.get('filename') or item.get('clip_id')}"]
        if item.get("category"):
            parts.append(f"分类：{item['category']}")
        if item.get("transcript_summary"):
            parts.append(f"字幕摘要：{item['transcript_summary']}")
        lines.append("- " + "；".join(parts))
    return "\n".join(lines)


def normalize_topics(raw_topics: Any, count: int) -> list[dict[str, Any]]:
    """校验并归一化大模型返回的选题：标题必填、分类仅四类之一或 null，最多取 count 条。"""
    if not isinstance(raw_topics, list):
        return []
    topics: list[dict[str, Any]] = []
    for item in raw_topics:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        category = item.get("suggested_category")
        if category not in CATEGORIES:
            category = None

        def _optional_text(key: str) -> str | None:
            value = item.get(key)
            if value is None:
                return None
            text = str(value).strip()
            return text or None

        topics.append(
            {
                "title": title,
                "angle": _optional_text("angle"),
                "hook": _optional_text("hook"),
                "suggested_category": category,
                "material_hint": _optional_text("material_hint"),
                "reason": _optional_text("reason"),
            }
        )
        if len(topics) >= count:
            break
    return topics


def save_topics(project_id, topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """整批写入 topics 表并返回落库后的选题（含 id / adopted_at 等）。"""
    saved: list[dict[str, Any]] = []
    with open_connection() as conn, conn.cursor() as cur:
        for topic in topics:
            cur.execute(
                """
                INSERT INTO topics (project_id, title, angle, hook, suggested_category, material_hint, reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, project_id, title, angle, hook, suggested_category, material_hint,
                          reason, adopted_at, created_at
                """,
                (
                    str(project_id),
                    topic["title"],
                    topic.get("angle"),
                    topic.get("hook"),
                    topic.get("suggested_category"),
                    topic.get("material_hint"),
                    topic.get("reason"),
                ),
            )
            saved.append(topic_row_to_dict(cur.fetchone()))
    return saved


def topic_row_to_dict(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]),
        "title": row["title"],
        "angle": row["angle"],
        "hook": row["hook"],
        "suggested_category": row["suggested_category"],
        "material_hint": row["material_hint"],
        "reason": row["reason"],
        "adopted_at": row["adopted_at"],
        "created_at": row["created_at"],
    }
