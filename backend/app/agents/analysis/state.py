"""视频分析 agent 状态与结构化输出模型。"""

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field

CATEGORIES: tuple[str, ...] = ("知识科普", "店面宣传", "日常活动展示", "顾客体验")
ContentCategory = Literal["知识科普", "店面宣传", "日常活动展示", "顾客体验"]


class HighlightItem(BaseModel):
    """单条高光选段（analysis.highlight 结构化输出元素）。"""

    clip_id: str = Field(description="素材 ID")
    start_seconds: float = Field(ge=0, description="选段起始秒")
    end_seconds: float = Field(gt=0, description="选段结束秒")
    score: float = Field(ge=0, le=100, description="高光分 0-100")
    reason: str = Field(description="入选理由")


class HighlightOutput(BaseModel):
    """高光评分输出（顶层为对象，符合 json_object 约定）。"""

    items: list[HighlightItem] = Field(min_length=1, description="按分数从高到低排序的高光选段")


class ClassifyOutput(BaseModel):
    """内容分类输出。"""

    category: ContentCategory = Field(description="四类之一")
    reason: str = Field(description="分类理由")


class AnalysisState(TypedDict, total=False):
    """视频分析 agent 一次 graph run（对应一条 ready 素材）的工单。"""

    # 上下文
    clip_id: str
    project_id: str
    working_path: str
    width: int
    height: int
    duration_seconds: float

    # 中间结果
    transcript_lines: list[dict[str, Any]]  # line_index / start_seconds / end_seconds / text
    shots: list[dict[str, Any]]  # shot_index / start_seconds / end_seconds
    silences: list[dict[str, Any]]  # start_seconds / end_seconds
    candidates: list[dict[str, Any]]  # start_seconds / end_seconds / text
    keyframes: list[dict[str, Any]]  # ref / sha256 / file_path / shot_index / timestamp_seconds

    # 大模型结果与来源标记
    highlights: list[dict[str, Any]]  # clip_id / start_seconds / end_seconds / score / reason
    highlight_source: str  # llm / heuristic
    content_category: str
    content_category_source: str  # llm / fallback
    degraded: bool
