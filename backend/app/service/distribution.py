"""宣发应用服务（ticket 14）：三平台物料生成 / 查看 / 发布状态回填（半自动，预留真实发布端口）。"""

from typing import Protocol

from app.agents.distribution import utils as distribution_utils
from app.agents.distribution.graph import run_distribution_agent
from app.agents.distribution.state import PLATFORMS
from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import exports as export_service

POST_COLUMNS = distribution_utils.POST_COLUMNS
VALID_STATUSES = ("pending", "published", "failed")


class PublishPort(Protocol):
    """v2 预留：真实平台自动发布端口。v1 为半自动（人工去平台发布后回填状态），不接平台 API。"""

    def publish(self, post: dict) -> dict: ...


def list_posts(export_id) -> list[dict]:
    export_service.get_export(export_id)  # 不存在时 404 export_not_found
    return distribution_utils.list_post_rows(export_id)


def generate_posts(export_id, *, llm_factory=None) -> dict:
    """生成 / 重新生成三平台发布物料；仅导出成功的成片可生成，失败不覆盖既有记录。"""
    export = export_service.get_export(export_id)
    if export["status"] != "succeeded":
        raise AppError("export_not_succeeded", "只有导出成功的成片可以生成宣发物料", 409)
    state = run_distribution_agent(export_id, llm_factory=llm_factory)
    if state.get("degraded") or not state.get("posts"):
        raise AppError(
            "distribution_failed", "宣发物料生成失败（大模型暂时不可用），请稍后重试", 503
        )
    return {"posts": state["posts"]}


def update_post(
    post_id,
    *,
    status: str,
    published_url: str | None = None,
    failure_reason: str | None = None,
) -> dict:
    """回填 / 回退发布状态：pending（待发布）/ published（可填成片链接）/ failed（可填失败原因）。"""
    if status not in VALID_STATUSES:
        raise AppError("invalid_status", "宣发状态只能是 pending / published / failed", 400)
    clean_url = (published_url or "").strip() or None
    clean_reason = (failure_reason or "").strip() or None
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM distribution_posts WHERE id = %s FOR UPDATE", (str(post_id),)
        )
        if cur.fetchone() is None:
            raise AppError("post_not_found", "宣发记录不存在", 404)
        if status == "published":
            cur.execute(
                "UPDATE distribution_posts SET status = 'published', published_url = %s, "
                "failure_reason = NULL, published_at = now(), updated_at = now() "
                f"WHERE id = %s RETURNING {POST_COLUMNS}",
                (clean_url, str(post_id)),
            )
        elif status == "failed":
            cur.execute(
                "UPDATE distribution_posts SET status = 'failed', published_url = NULL, "
                "failure_reason = %s, published_at = NULL, updated_at = now() "
                f"WHERE id = %s RETURNING {POST_COLUMNS}",
                (clean_reason, str(post_id)),
            )
        else:
            cur.execute(
                "UPDATE distribution_posts SET status = 'pending', published_url = NULL, "
                "failure_reason = NULL, published_at = NULL, updated_at = now() "
                f"WHERE id = %s RETURNING {POST_COLUMNS}",
                (str(post_id),),
            )
        return distribution_utils.post_row_to_dict(cur.fetchone())
