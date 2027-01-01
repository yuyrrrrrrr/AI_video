"""口播脚本应用服务（ticket 07）：列表 / 单独生成 / 编辑。"""

from app.agents.director import utils as director_utils
from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import projects as project_service

SCRIPT_COLUMNS = "id, project_id, topic_id, content, created_at, updated_at"


def _script_dict(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]),
        "topic_id": str(row["topic_id"]) if row["topic_id"] else None,
        "content": row["content"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_scripts(project_id) -> list[dict]:
    project_service.require_project(project_id)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {SCRIPT_COLUMNS} FROM scripts WHERE project_id = %s "
            "ORDER BY updated_at DESC, id",
            (str(project_id),),
        )
        return [_script_dict(row) for row in cur.fetchall()]


def update_script(script_id, content: str) -> dict:
    content = (content or "").strip()
    if not content:
        raise AppError("validation_error", "脚本内容不能为空", 422)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE scripts SET content = %s, updated_at = now() WHERE id = %s "
            f"RETURNING {SCRIPT_COLUMNS}",
            (content, str(script_id)),
        )
        row = cur.fetchone()
    if row is None:
        raise AppError("script_not_found", "脚本不存在", 404)
    return _script_dict(row)


def generate_script(project_id, topic_id, *, llm_factory=None) -> dict:
    """携带 topic_id 单独生成 / 重新生成口播脚本并落库（能力 director.script）。"""
    project_service.require_project(project_id)
    topic = director_utils.get_topic(topic_id, project_id)
    if topic is None:
        raise AppError("topic_not_found", "选题不存在或不属于该项目", 404)
    clips = director_utils.load_analysis_context(project_id)
    topic_payload = {
        **topic,
        "id": str(topic["id"]),
        "project_id": str(topic["project_id"]),
    }
    content, degraded = director_utils.generate_script_content(
        topic_payload, clips, llm_factory=llm_factory
    )
    script_id = director_utils.save_script(project_id, str(topic["id"]), content)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {SCRIPT_COLUMNS} FROM scripts WHERE id = %s", (script_id,))
        row = cur.fetchone()
    return {"script": _script_dict(row), "degraded": degraded}
