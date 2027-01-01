"""编导 agent 状态与结构化输出模型。"""

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field

CATEGORIES: tuple[str, ...] = ("知识科普", "店面宣传", "日常活动展示", "顾客体验")
ContentCategory = Literal["知识科普", "店面宣传", "日常活动展示", "顾客体验"]


class ScriptOutput(BaseModel):
    """有选题时的口播脚本结构化输出。"""

    content: str = Field(min_length=1, description="口播脚本全文")


class ProofreadLine(BaseModel):
    clip_id: str = Field(description="素材 ID")
    line_index: int = Field(ge=0, description="字幕行号")
    text: str = Field(min_length=1, description="校对后的字幕文本")


class ProofreadOutput(BaseModel):
    """无选题时的字幕校对结构化输出（只校对不改写语义）。"""

    lines: list[ProofreadLine] = Field(default_factory=list, description="校对后的字幕行")


class DirectorState(TypedDict, total=False):
    """编导 agent 一次 graph run（对应一次草稿生成请求）的工单。"""

    project_id: str
    target_duration_seconds: int
    candidate_count: int
    topic_id: str | None

    # 上下文
    topic: dict[str, Any] | None
    clips: list[dict[str, Any]]  # 各 ready 素材的分析结果（高光 / 字幕 / 分类）
    corrected_transcript: dict[str, list[dict[str, Any]]]  # clip_id -> 校对后的字幕行

    # 文案节点
    script_id: str | None
    script_content: str | None
    degraded: bool

    # 编排节点产出
    drafts: list[dict[str, Any]]
    warning: str | None
