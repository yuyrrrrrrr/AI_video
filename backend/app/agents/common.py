"""Agent 公共约定（ticket 12 / ADR-0002）。

- `AgentType` 枚举值为四个 agent 子包 slug；
- 大模型能力名采用 `<agent>.<node>` 命名空间（测试能力保持 `test`）；
- `prompt_version` 由各 agent 的 prompts.py 声明（建议 `<node>.v<版本>`，如 highlight.v1）；
- agent 节点统一通过 `call_agent_llm` 经大模型工厂调用（保留主备路由、三层兜底、llm_call_logs），
  不引入 LangChain 的 LLM 封装。
"""

from enum import StrEnum
from typing import Any

from app.core.llmfactory import ImageInput, LLMRequest, LLMResult, get_llm_factory


class AgentType(StrEnum):
    ANALYSIS = "analysis"
    DIRECTOR = "director"
    IDEATION = "ideation"
    DISTRIBUTION = "distribution"


# 大模型能力名（<agent>.<node>）与测试能力
CAP_ANALYSIS_HIGHLIGHT = "analysis.highlight"
CAP_ANALYSIS_CLASSIFY = "analysis.classify"
CAP_DIRECTOR_SCRIPT = "director.script"
CAP_IDEATION_TOPICS = "ideation.topics"
CAP_DISTRIBUTION_COPY = "distribution.copy"
CAP_TEST = "test"

ALL_CAPABILITIES: tuple[str, ...] = (
    CAP_ANALYSIS_HIGHLIGHT,
    CAP_ANALYSIS_CLASSIFY,
    CAP_DIRECTOR_SCRIPT,
    CAP_IDEATION_TOPICS,
    CAP_DISTRIBUTION_COPY,
    CAP_TEST,
)


def agent_capability(agent: AgentType, node: str) -> str:
    """拼出 `<agent>.<node>` 命名空间能力名。"""
    return f"{agent.value}.{node}"


def call_agent_llm(
    *,
    agent: AgentType,
    node: str,
    prompt_version: str,
    system_prompt: str,
    user_prompt: str,
    output_schema: dict[str, Any] | None,
    fallback: Any = None,
    images: list[ImageInput] | None = None,
    project_id: str | None = None,
    llm_factory=None,
) -> LLMResult:
    """agent 节点调用大模型工厂的统一入口（结构化输出 + 兜底 + 调用记录）。"""
    request = LLMRequest(
        capability=agent_capability(agent, node),
        prompt_version=prompt_version,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        output_schema=output_schema,
        images=list(images or []),
        project_id=project_id,
        fallback=fallback,
    )
    factory = llm_factory or get_llm_factory()
    return factory.invoke(request)
