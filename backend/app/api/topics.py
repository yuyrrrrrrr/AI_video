from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator

from app.core.llmfactory import get_llm_factory
from app.service import topics as topic_service

router = APIRouter(tags=["topics"])


class TopicGenerateRequest(BaseModel):
    store_or_product: str | None = Field(default=None, max_length=200)
    target_audience: str | None = Field(default=None, max_length=200)
    focus: str | None = Field(default=None, max_length=200)
    extra_notes: str | None = Field(default=None, max_length=1000)
    count: int | None = None


class TopicUpdateRequest(BaseModel):
    title: str | None = None
    angle: str | None = None
    hook: str | None = None
    suggested_category: str | None = None
    material_hint: str | None = None
    reason: str | None = None

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        title = value.strip()
        if not title:
            raise ValueError("选题标题不能为空")
        return title


@router.post("/projects/{project_id}/topics/generate")
def generate_topics(project_id: UUID, payload: TopicGenerateRequest | None = None):
    """点子王同步生成选题并落库（v1 不联网、不接 RAG；无素材项目也可生成）。"""
    payload = payload or TopicGenerateRequest()
    return topic_service.generate_topics(
        project_id,
        store_or_product=payload.store_or_product,
        target_audience=payload.target_audience,
        focus=payload.focus,
        extra_notes=payload.extra_notes,
        count=payload.count,
        llm_factory=get_llm_factory(),
    )


@router.get("/projects/{project_id}/topics")
def list_topics(project_id: UUID):
    return topic_service.list_topics(project_id)


@router.patch("/topics/{topic_id}")
def update_topic(topic_id: UUID, payload: TopicUpdateRequest):
    """编辑选题字段。"""
    return topic_service.update_topic(topic_id, payload.model_dump(exclude_unset=True))


@router.post("/topics/{topic_id}/adopt")
def adopt_topic(topic_id: UUID):
    """采用选题（同一项目只采用一条，采用新选题自动清空旧采用；重复采用幂等）。"""
    return topic_service.adopt_topic(topic_id)


@router.delete("/topics/{topic_id}/adopt")
def unadopt_topic(topic_id: UUID):
    """取消采用（幂等）。"""
    return topic_service.unadopt_topic(topic_id)
