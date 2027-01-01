"""编导 agent 节点：load_context → script → arrange → save。"""

import json

from app.agents.common import AgentType, call_agent_llm
from app.agents.director import prompts, utils
from app.agents.director.state import (
    DirectorState,
    ProofreadOutput,
)
from app.core.llmfactory import get_llm_factory
from app.service import projects as project_service


def load_context_node(state: DirectorState) -> dict:
    project_id = state["project_id"]
    project_service.require_project(project_id)  # 不存在时抛业务异常（worker 记为任务失败）
    clips = utils.load_analysis_context(project_id)
    if not clips:
        raise RuntimeError("项目还没有可用的视频分析结果（高光选段），请先完成素材分析")
    topic = None
    topic_id = state.get("topic_id")
    if topic_id:
        row = utils.get_topic(topic_id, project_id)
        if row is None:
            raise RuntimeError(f"选题不存在或不属于该项目：{topic_id}")
        topic = {
            **row,
            "id": str(row["id"]),
            "project_id": str(row["project_id"]),
        }
    return {"clips": clips, "topic": topic}


def script_node(state: DirectorState, *, llm_factory) -> dict:
    """文案节点：有选题 → 复用已有口播脚本 / 生成并落库；无选题 → 只校对字幕不改写语义。"""
    clips = state.get("clips", [])
    topic = state.get("topic")

    if topic:
        existing = utils.get_script_for_topic(topic["id"])
        if existing is not None:
            return {
                "script_id": str(existing["id"]),
                "script_content": existing["content"],
                "corrected_transcript": utils.identity_transcript(clips),
                "degraded": False,
            }
        content, degraded = utils.generate_script_content(topic, clips, llm_factory=llm_factory)
        script_id = utils.save_script(state["project_id"], topic["id"], content)
        return {
            "script_id": script_id,
            "script_content": content,
            "corrected_transcript": utils.identity_transcript(clips),
            "degraded": degraded,
        }

    flat_lines = [
        {"clip_id": clip["clip_id"], "line_index": line["line_index"], "text": line["text"]}
        for clip in clips
        for line in clip.get("transcript_lines", [])
    ]
    fallback = {"lines": flat_lines}
    result = call_agent_llm(
        agent=AgentType.DIRECTOR,
        node="script",
        prompt_version=prompts.PROOFREAD_PROMPT_VERSION,
        system_prompt=prompts.PROOFREAD_SYSTEM_PROMPT,
        user_prompt=prompts.PROOFREAD_USER_PROMPT.format(
            lines_json=json.dumps(flat_lines, ensure_ascii=False)
        ),
        output_schema=ProofreadOutput.model_json_schema(),
        fallback=fallback,
        project_id=state["project_id"],
        llm_factory=llm_factory,
    )
    corrected = utils.apply_proofread(
        clips, result.data if isinstance(result.data, dict) else fallback
    )
    return {
        "corrected_transcript": corrected,
        "script_id": None,
        "script_content": None,
        "degraded": bool(result.degraded),
    }


def arrange_node(state: DirectorState) -> dict:
    drafts, warning = utils.arrange_drafts(
        clips=state.get("clips", []),
        corrected_transcript=state.get("corrected_transcript") or {},
        target_duration=state["target_duration_seconds"],
        candidate_count=state["candidate_count"],
        topic=state.get("topic"),
        script_content=state.get("script_content"),
    )
    return {"drafts": drafts, "warning": warning}


def save_node(state: DirectorState) -> dict:
    saved_ids = utils.save_drafts(
        state["project_id"],
        state.get("drafts", []),
        target_duration_seconds=state["target_duration_seconds"],
    )
    drafts = [
        {**draft, "id": draft_id}
        for draft, draft_id in zip(state.get("drafts", []), saved_ids)
    ]
    return {"drafts": drafts}
