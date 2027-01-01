"""选题应用服务（ticket 13）：点子王生成、列表、编辑、采用（互斥）/ 取消采用。"""

from app.agents.ideation import utils as ideation_utils
from app.agents.ideation.graph import run_ideation_agent
from app.config import get_settings
from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import projects as project_service

TOPIC_COLUMNS = (
    "id, project_id, title, angle, hook, suggested_category, material_hint, reason, "
    "adopted_at, created_at"
)
EDITABLE_FIELDS = ("title", "angle", "hook", "suggested_category", "material_hint", "reason")
CATEGORIES = ("知识科普", "店面宣传", "日常活动展示", "顾客体验")


def _topic_dict(row: dict) -> dict:
    return ideation_utils.topic_row_to_dict(row)


def _get_topic_row(cur, topic_id) -> dict:
    cur.execute(f"SELECT {TOPIC_COLUMNS} FROM topics WHERE id = %s", (str(topic_id),))
    row = cur.fetchone()
    if row is None:
        raise AppError("topic_not_found", "选题不存在", 404)
    return row


def list_topics(project_id) -> list[dict]:
    project_service.require_project(project_id)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {TOPIC_COLUMNS} FROM topics WHERE project_id = %s "
            "ORDER BY created_at DESC, id",
            (str(project_id),),
        )
        return [_topic_dict(row) for row in cur.fetchall()]


def generate_topics(
    project_id,
    *,
    store_or_product: str | None = None,
    target_audience: str | None = None,
    focus: str | None = None,
    extra_notes: str | None = None,
    count: int | None = None,
    llm_factory=None,
) -> dict:
    """同步调用点子王 agent 生成选题并落库；大模型兜底 / 无效输出不落库，返回明确失败可重试。"""
    project_service.require_project(project_id)
    settings = get_settings()
    chosen_count = settings.ideation_default_count if count is None else count
    if not (1 <= chosen_count <= 10):
        raise AppError("invalid_topic_count", "选题数量需在 1–10 之间", 400)

    state = run_ideation_agent(
        project_id,
        store_or_product=store_or_product,
        target_audience=target_audience,
        focus=focus,
        extra_notes=extra_notes,
        count=chosen_count,
        llm_factory=llm_factory,
    )
    if state.get("degraded") or not state.get("topics"):
        raise AppError(
            "ideation_failed", "选题生成失败（大模型暂时不可用），请稍后重试", 503
        )
    return {"topics": state["topics"]}


def update_topic(topic_id, changes: dict) -> dict:
    """编辑选题字段（仅更新传入的字段）。"""
    updates: dict = {}
    for field in EDITABLE_FIELDS:
        if field not in changes:
            continue
        value = changes[field]
        if field == "title":
            text = (value or "").strip()
            if not text:
                raise AppError("validation_error", "选题标题不能为空", 422)
            updates["title"] = text
        elif field == "suggested_category":
            if value in (None, ""):
                updates["suggested_category"] = None
            elif value not in CATEGORIES:
                raise AppError(
                    "invalid_category",
                    "建议内容分类必须是：知识科普 / 店面宣传 / 日常活动展示 / 顾客体验",
                    400,
                )
            else:
                updates["suggested_category"] = value
        else:
            updates[field] = None if value is None else str(value).strip() or None
    with open_connection() as conn, conn.cursor() as cur:
        row = _get_topic_row(cur, topic_id)
        if updates:
            assignments = ", ".join(f"{field} = %s" for field in updates)
            cur.execute(
                f"UPDATE topics SET {assignments} WHERE id = %s RETURNING {TOPIC_COLUMNS}",
                (*updates.values(), str(topic_id)),
            )
            row = cur.fetchone()
        return _topic_dict(row)


def adopt_topic(topic_id) -> dict:
    """采用选题：同一项目同一时间只采用一条（采用新选题时自动清空旧的 adopted_at），重复采用幂等。"""
    with open_connection() as conn, conn.cursor() as cur:
        row = _get_topic_row(cur, topic_id)
        cur.execute(
            "UPDATE topics SET adopted_at = NULL WHERE project_id = %s AND id <> %s "
            "AND adopted_at IS NOT NULL",
            (str(row["project_id"]), str(topic_id)),
        )
        cur.execute(
            f"UPDATE topics SET adopted_at = COALESCE(adopted_at, now()) WHERE id = %s "
            f"RETURNING {TOPIC_COLUMNS}",
            (str(topic_id),),
        )
        return _topic_dict(cur.fetchone())


def unadopt_topic(topic_id) -> dict:
    """取消采用（幂等）。"""
    with open_connection() as conn, conn.cursor() as cur:
        _get_topic_row(cur, topic_id)
        cur.execute(
            f"UPDATE topics SET adopted_at = NULL WHERE id = %s RETURNING {TOPIC_COLUMNS}",
            (str(topic_id),),
        )
        return _topic_dict(cur.fetchone())
