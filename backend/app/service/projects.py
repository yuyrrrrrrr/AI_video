"""项目应用服务：项目列表 / 创建 / 打开 / 重命名 / 删除（级联删除素材与文件）。"""

from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import storage

PROJECT_COLUMNS = "id, name, content_category, content_category_source, created_at, updated_at"


def list_projects() -> list[dict]:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {PROJECT_COLUMNS} FROM projects ORDER BY created_at DESC, id")
        return cur.fetchall()


def create_project(name: str) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO projects (name) VALUES (%s) RETURNING {PROJECT_COLUMNS}", (name,))
        return cur.fetchone()


def get_project(project_id) -> dict | None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {PROJECT_COLUMNS} FROM projects WHERE id = %s", (str(project_id),))
        return cur.fetchone()


def require_project(project_id) -> dict:
    project = get_project(project_id)
    if project is None:
        raise AppError("project_not_found", "项目不存在", 404)
    return project


def rename_project(project_id, name: str) -> dict:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE projects SET name = %s, updated_at = now() WHERE id = %s "
            f"RETURNING {PROJECT_COLUMNS}",
            (name, str(project_id)),
        )
        row = cur.fetchone()
    if row is None:
        raise AppError("project_not_found", "项目不存在", 404)
    return row


def delete_project(project_id) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM projects WHERE id = %s", (str(project_id),))
        if cur.fetchone() is None:
            raise AppError("project_not_found", "项目不存在", 404)
        cur.execute("SELECT id FROM source_clips WHERE project_id = %s", (str(project_id),))
        clip_ids = [str(row["id"]) for row in cur.fetchall()]
        cur.execute("DELETE FROM projects WHERE id = %s", (str(project_id),))

    storage.remove_path(storage.project_dir(project_id))
    for clip_id in clip_ids:
        storage.remove_path(storage.storage_root() / storage.import_tmp_rel_dir(clip_id))
