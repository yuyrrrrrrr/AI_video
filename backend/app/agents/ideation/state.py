"""点子王 agent 状态与结构化输出模型。"""

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field

CATEGORIES: tuple[str, ...] = ("知识科普", "店面宣传", "日常活动展示", "顾客体验")
ContentCategory = Literal["知识科普", "店面宣传", "日常活动展示", "顾客体验"]


class TopicDraft(BaseModel):
    """单条选题（ideation.topics 结构化输出元素）。"""

    title: str = Field(min_length=1, description="选题标题")
    angle: str | None = Field(default=None, description="切入角度")
    hook: str | None = Field(default=None, description="开头钩子句")
    suggested_category: ContentCategory | None = Field(default=None, description="建议内容分类")
    material_hint: str | None = Field(default=None, description="匹配的素材 / 选段建议")
    reason: str | None = Field(default=None, description="为什么适合这家店")


class TopicsOutput(BaseModel):
    topics: list[TopicDraft] = Field(default_factory=list, description="选题列表")


class IdeationState(TypedDict, total=False):
    project_id: str
    store_or_product: str | None
    target_audience: str | None
    focus: str | None
    extra_notes: str | None
    count: int

    material_context: list[dict[str, Any]]
    topics: list[dict[str, Any]]
    degraded: bool
