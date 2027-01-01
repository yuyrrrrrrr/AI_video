from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, field_validator


def _normalize_project_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise ValueError("项目名称不能为空")
    if len(name) > 100:
        raise ValueError("项目名称不能超过 100 个字符")
    return name


class ProjectCreate(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _normalize_project_name(value)


class ProjectRename(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return _normalize_project_name(value)


class ProjectOut(BaseModel):
    id: UUID
    name: str
    content_category: str | None = None
    content_category_source: str | None = None
    created_at: datetime
    updated_at: datetime


class ClipOut(BaseModel):
    id: UUID
    project_id: UUID
    original_filename: str
    needs_masking: bool
    status: str
    failure_reason: str | None = None
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    rotation_degrees: int = 0
    analysis_status: str = "idle"
    content_category: str | None = None
    content_category_source: str | None = None
    created_at: datetime
    updated_at: datetime


class ClipUpdate(BaseModel):
    needs_masking: bool


class CategoryUpdate(BaseModel):
    content_category: str


class ProjectDetail(ProjectOut):
    clips: list[ClipOut] = []
