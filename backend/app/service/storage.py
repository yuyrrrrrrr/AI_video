"""本地存储路径约定：数据库只存相对 storage_root 的路径，绝对路径由 settings 解析。"""

import shutil
from pathlib import Path

from app.config import get_settings


def storage_root() -> Path:
    return get_settings().storage_root


def resolve(relative_path: str) -> Path:
    return storage_root() / relative_path


def project_dir(project_id) -> Path:
    return storage_root() / "projects" / str(project_id)


def clip_rel_dir(project_id, clip_id) -> str:
    return f"projects/{project_id}/clips/{clip_id}"


def clip_dir(project_id, clip_id) -> Path:
    return storage_root() / clip_rel_dir(project_id, clip_id)


def working_rel_path(project_id, clip_id) -> str:
    return f"{clip_rel_dir(project_id, clip_id)}/working.mp4"


def working_path(project_id, clip_id) -> Path:
    return clip_dir(project_id, clip_id) / "working.mp4"


def archive_original_rel_path(project_id, clip_id, original_filename: str) -> str:
    suffix = Path(original_filename).suffix.lower()
    return f"{clip_rel_dir(project_id, clip_id)}/original{suffix}"


def import_tmp_rel_dir(clip_id) -> str:
    return f"import_tmp/{clip_id}"


def import_tmp_rel_path(clip_id, original_filename: str) -> str:
    return f"{import_tmp_rel_dir(clip_id)}/{Path(original_filename).name}"


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def remove_path(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists():
        path.unlink(missing_ok=True)
