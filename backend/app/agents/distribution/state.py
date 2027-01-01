"""宣发 agent 状态与结构化输出模型。"""

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field

PLATFORMS: tuple[str, ...] = ("douyin", "xiaohongshu", "shipinhao")
PlatformName = Literal["douyin", "xiaohongshu", "shipinhao"]


class PlatformMaterial(BaseModel):
    """单个平台的发布物料（distribution.copy 结构化输出元素）。"""

    platform: PlatformName = Field(description="平台：douyin / xiaohongshu / shipinhao")
    title: str = Field(min_length=1, description="标题")
    body: str = Field(min_length=1, description="正文文案")
    hashtags: list[str] = Field(default_factory=list, description="话题标签列表")
    cover_suggestion: str | None = Field(default=None, description="封面建议文案")
    schedule_suggestion: str | None = Field(default=None, description="建议发布时机")


class DistributionOutput(BaseModel):
    posts: list[PlatformMaterial] = Field(default_factory=list, description="三平台发布物料")


class DistributionState(TypedDict, total=False):
    export_id: str
    project_id: str
    draft_id: str

    context: dict[str, Any]
    posts: list[dict[str, Any]]
    degraded: bool
