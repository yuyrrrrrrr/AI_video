"""宣发 agent 节点：load_context → generate → save。"""

from app.agents.common import AgentType, call_agent_llm
from app.agents.distribution import prompts, utils
from app.agents.distribution.state import DistributionOutput, DistributionState
from app.core.llmfactory import get_llm_factory


def load_context_node(state: DistributionState) -> dict:
    context = utils.load_export_context(state["export_id"])
    if context is None:
        raise RuntimeError("导出记录不存在")
    if context["export_status"] != "succeeded":
        raise RuntimeError("只有导出成功的成片可以生成宣发物料")
    return {
        "project_id": context["project_id"],
        "draft_id": context["draft_id"],
        "context": context,
    }


def generate_node(state: DistributionState, *, llm_factory) -> dict:
    context = state.get("context", {})
    user_prompt = prompts.DISTRIBUTION_USER_PROMPT.format(
        project_name=context.get("project_name") or "（未命名项目）",
        content_category=context.get("content_category") or "（未分类）",
        duration_seconds=context.get("duration_seconds") or 0,
        subtitles_text="\n".join(context.get("subtitles") or []) or "（无字幕）",
        script_text=(context.get("script") or "（无口播脚本）"),
    )
    result = call_agent_llm(
        agent=AgentType.DISTRIBUTION,
        node="copy",
        prompt_version=prompts.COPY_PROMPT_VERSION,
        system_prompt=prompts.DISTRIBUTION_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        output_schema=DistributionOutput.model_json_schema(),
        fallback={"posts": []},
        project_id=context.get("project_id"),
        llm_factory=llm_factory,
    )
    if result.degraded:
        return {"posts": [], "degraded": True}
    raw_posts = result.data.get("posts") if isinstance(result.data, dict) else None
    posts = utils.normalize_posts(raw_posts, state["export_id"])
    if posts is None:
        return {"posts": [], "degraded": True}
    return {"posts": posts, "degraded": False}


def save_node(state: DistributionState) -> dict:
    if state.get("degraded") or not state.get("posts"):
        return {}
    saved = utils.save_posts(state["export_id"], state["posts"])
    return {"posts": saved}
