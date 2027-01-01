"""点子王 agent 节点：load_context → generate → save。"""

import json

from app.agents.common import AgentType, call_agent_llm
from app.agents.ideation import prompts, utils
from app.agents.ideation.state import IdeationState, TopicsOutput
from app.core.llmfactory import get_llm_factory
from app.service import projects as project_service


def load_context_node(state: IdeationState) -> dict:
    project_service.require_project(state["project_id"])
    material_context = utils.load_material_context(state["project_id"])
    return {"material_context": material_context}


def generate_node(state: IdeationState, *, llm_factory) -> dict:
    count = int(state.get("count") or 5)
    user_prompt = prompts.TOPICS_USER_PROMPT.format(
        count=count,
        store_or_product=(state.get("store_or_product") or "未提供").strip() or "未提供",
        target_audience=(state.get("target_audience") or "未提供").strip() or "未提供",
        focus=(state.get("focus") or "未提供").strip() or "未提供",
        extra_notes=(state.get("extra_notes") or "未提供").strip() or "未提供",
        material_context=utils.format_material_context(state.get("material_context", [])),
    )
    result = call_agent_llm(
        agent=AgentType.IDEATION,
        node="topics",
        prompt_version=prompts.TOPICS_PROMPT_VERSION,
        system_prompt=prompts.TOPICS_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        output_schema=TopicsOutput.model_json_schema(),
        fallback={"topics": []},
        project_id=state["project_id"],
        llm_factory=llm_factory,
    )
    if result.degraded:
        # 兜底占位内容不当作有效选题落库，由服务层返回明确失败
        return {"topics": [], "degraded": True}
    raw_topics = result.data.get("topics") if isinstance(result.data, dict) else None
    topics = utils.normalize_topics(raw_topics, count)
    if not topics:
        return {"topics": [], "degraded": True}
    return {"topics": topics, "degraded": False}


def save_node(state: IdeationState) -> dict:
    if state.get("degraded") or not state.get("topics"):
        return {}
    saved = utils.save_topics(state["project_id"], state["topics"])
    return {"topics": saved}
