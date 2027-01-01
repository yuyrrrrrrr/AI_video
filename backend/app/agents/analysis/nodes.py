"""视频分析 agent 节点：load_context → transcribe → detect_shots → detect_silences → build_candidates → score_highlights → classify → save。"""

import json
from pathlib import Path

from app.agents.analysis import prompts, utils
from app.agents.analysis.state import (
    CATEGORIES,
    AnalysisState,
    ClassifyOutput,
    HighlightOutput,
)
from app.agents.common import AgentType, call_agent_llm
from app.config import get_settings
from app.core.llmfactory import get_llm_factory
from app.service import clips as clip_service
from app.service import keyframes as keyframe_service
from app.service import shots as shot_service
from app.service import silence as silence_service
from app.service import storage
from app.service.asr import extract_asr_audio, get_asr_adapter
from app.service.subtitles import build_subtitle_lines


def load_context_node(state: AnalysisState) -> dict:
    clip_id = state["clip_id"]
    record = clip_service.get_clip_record(clip_id)
    if record is None:
        raise RuntimeError(f"素材不存在：{clip_id}")
    if record["status"] != "ready" or not record["file_path"]:
        raise RuntimeError("素材尚未就绪，无法分析")
    working = storage.resolve(record["file_path"])
    if not working.exists():
        raise RuntimeError("素材工作副本不存在")
    return {
        "project_id": str(record["project_id"]),
        "working_path": str(working),
        "width": int(record["width"]),
        "height": int(record["height"]),
        "duration_seconds": float(record["duration_seconds"]),
    }


def transcribe_node(state: AnalysisState, *, asr_adapter) -> dict:
    settings = get_settings()
    working = Path(state["working_path"])
    wav_path = working.parent / "asr.wav"
    try:
        extract_asr_audio(working, wav_path)
        segments = asr_adapter.transcribe(wav_path)
    finally:
        wav_path.unlink(missing_ok=True)
    lines = build_subtitle_lines(
        segments,
        max_chars=settings.subtitle_max_chars,
        min_duration=settings.subtitle_min_duration_seconds,
        max_duration=settings.subtitle_max_duration_seconds,
        pause_break=settings.subtitle_pause_break_seconds,
        min_fragment=settings.subtitle_min_fragment_seconds,
    )
    return {
        "transcript_lines": [
            {
                "line_index": index,
                "start_seconds": line.start_seconds,
                "end_seconds": line.end_seconds,
                "text": line.text,
            }
            for index, line in enumerate(lines)
        ]
    }


def detect_shots_node(state: AnalysisState) -> dict:
    shots = shot_service.detect_shots(Path(state["working_path"]))
    return {
        "shots": [
            {
                "shot_index": shot.index,
                "start_seconds": shot.start_seconds,
                "end_seconds": shot.end_seconds,
            }
            for shot in shots
        ]
    }


def detect_silences_node(state: AnalysisState) -> dict:
    silences = silence_service.detect_silences(Path(state["working_path"]))
    return {
        "silences": [
            {"start_seconds": item.start_seconds, "end_seconds": item.end_seconds}
            for item in silences
        ]
    }


def build_candidates_node(state: AnalysisState) -> dict:
    working_parent = Path(state["working_path"]).parent
    shots = [
        shot_service.Shot(
            index=shot["shot_index"],
            start_seconds=shot["start_seconds"],
            end_seconds=shot["end_seconds"],
        )
        for shot in state.get("shots", [])
        if shot["end_seconds"] > shot["start_seconds"]
    ]
    if not shots:
        shots = [
            shot_service.Shot(
                index=0, start_seconds=0.0, end_seconds=state["duration_seconds"]
            )
        ]
    # 关键帧一律从该素材的工作版本（打码版）生成；重分析时先清掉旧关键帧
    keyframes_dir = working_parent / "keyframes"
    storage.remove_path(keyframes_dir)
    extracted = keyframe_service.extract_keyframes(
        Path(state["working_path"]), shots, keyframes_dir
    )
    keyframes = [
        {
            "ref": f"keyframes/{Path(item.file_path).name}",
            "sha256": item.sha256,
            "file_path": item.file_path,
            "shot_index": item.shot_index,
            "timestamp_seconds": item.timestamp_seconds,
        }
        for item in extracted
    ]
    candidates = utils.build_candidates(
        state.get("shots", []),
        state.get("transcript_lines", []),
        state["duration_seconds"],
    )
    return {"candidates": candidates, "keyframes": keyframes}


def score_highlights_node(state: AnalysisState, *, llm_factory) -> dict:
    clip_id = state["clip_id"]
    duration = state["duration_seconds"]
    candidates = state.get("candidates", [])
    fallback_items = utils.heuristic_highlights(
        clip_id, candidates, state.get("transcript_lines", []), state.get("silences", [])
    )
    keyframes = state.get("keyframes", [])
    images = [utils.keyframe_image_input(keyframe) for keyframe in keyframes]
    keyframes_json = json.dumps(
        [
            {
                "ref": keyframe["ref"],
                "shot_index": keyframe["shot_index"],
                "timestamp_seconds": keyframe["timestamp_seconds"],
            }
            for keyframe in keyframes
        ],
        ensure_ascii=False,
    )
    user_prompt = prompts.HIGHLIGHT_USER_PROMPT.format(
        clip_id=clip_id,
        duration_seconds=duration,
        category_hint="（尚未分类）",
        candidates_json=json.dumps(candidates, ensure_ascii=False),
        shots_json=json.dumps(state.get("shots", []), ensure_ascii=False),
        silences_json=json.dumps(state.get("silences", []), ensure_ascii=False),
        keyframes_json=keyframes_json,
    )
    result = call_agent_llm(
        agent=AgentType.ANALYSIS,
        node="highlight",
        prompt_version=prompts.HIGHLIGHT_PROMPT_VERSION,
        system_prompt=prompts.HIGHLIGHT_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        output_schema=HighlightOutput.model_json_schema(),
        fallback={"items": fallback_items},
        images=images,
        project_id=state.get("project_id"),
        llm_factory=llm_factory,
    )
    if result.degraded:
        items, source = fallback_items, "heuristic"
    else:
        raw_items = result.data.get("items") if isinstance(result.data, dict) else None
        normalized = utils.normalize_highlight_items(raw_items, clip_id, duration)
        if normalized is None:
            items, source = fallback_items, "heuristic"
        else:
            items, source = normalized, "llm"
    return {
        "highlights": items,
        "highlight_source": source,
        "degraded": bool(result.degraded) or source != "llm",
    }


def classify_node(state: AnalysisState, *, llm_factory) -> dict:
    transcript_text = (
        "\n".join(
            f"[{line['start_seconds']:.1f}-{line['end_seconds']:.1f}] {line['text']}"
            for line in state.get("transcript_lines", [])
        )
        or "（无口播转写）"
    )
    keyframes = state.get("keyframes", [])
    images = [utils.keyframe_image_input(keyframe) for keyframe in keyframes]
    keyframes_json = json.dumps(
        [
            {
                "ref": keyframe["ref"],
                "shot_index": keyframe["shot_index"],
                "timestamp_seconds": keyframe["timestamp_seconds"],
            }
            for keyframe in keyframes
        ],
        ensure_ascii=False,
    )
    user_prompt = prompts.CLASSIFY_USER_PROMPT.format(
        clip_id=state["clip_id"],
        duration_seconds=state["duration_seconds"],
        transcript_text=transcript_text,
        keyframes_json=keyframes_json,
    )
    fallback = {"category": "知识科普", "reason": "模型调用失败，按知识科普兜底"}
    result = call_agent_llm(
        agent=AgentType.ANALYSIS,
        node="classify",
        prompt_version=prompts.CLASSIFY_PROMPT_VERSION,
        system_prompt=prompts.CLASSIFY_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        output_schema=ClassifyOutput.model_json_schema(),
        fallback=fallback,
        images=images,
        project_id=state.get("project_id"),
        llm_factory=llm_factory,
    )
    degraded = bool(state.get("degraded")) or bool(result.degraded)
    if result.degraded:
        category, source = "知识科普", "fallback"
    else:
        raw = result.data if isinstance(result.data, dict) else {}
        category_value = raw.get("category")
        if category_value in CATEGORIES:
            category, source = category_value, "llm"
        else:
            category, source, degraded = "知识科普", "fallback", True
    return {
        "content_category": category,
        "content_category_source": source,
        "degraded": degraded,
    }


def save_node(state: AnalysisState) -> dict:
    utils.save_analysis_results(state)
    return {}
