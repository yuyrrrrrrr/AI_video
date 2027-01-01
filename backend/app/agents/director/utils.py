"""编导 agent 本地工具：分析上下文读取、脚本持久化、确定性编排算法与草稿落库。"""

import json
from typing import Any

from app.agents.common import AgentType, call_agent_llm
from app.agents.director import prompts
from app.agents.director.state import (
    CATEGORIES,
    ProofreadOutput,
    ScriptOutput,
)
from app.db.connection import open_connection

MIN_SUBTITLE_SECONDS = 0.2
MIN_SEGMENT_SECONDS = 1.0


def _overlap(start: float, end: float, other_start: float, other_end: float) -> float:
    return max(0.0, min(end, other_end) - max(start, other_start))


# ── 上下文读取 ──


def load_analysis_context(project_id) -> list[dict[str, Any]]:
    """读取项目内 ready 素材的分析结果（仅包含有高光选段的素材）。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, original_filename, duration_seconds, content_category, "
            "content_category_source FROM source_clips "
            "WHERE project_id = %s AND status = 'ready' ORDER BY created_at, id",
            (str(project_id),),
        )
        clips_rows = cur.fetchall()
        clips: list[dict[str, Any]] = []
        for clip in clips_rows:
            clip_id = str(clip["id"])
            cur.execute(
                "SELECT start_seconds, end_seconds, score, reason FROM clip_highlights "
                "WHERE clip_id = %s ORDER BY score DESC, start_seconds",
                (clip_id,),
            )
            highlights = [
                {
                    "start_seconds": float(row["start_seconds"]),
                    "end_seconds": float(row["end_seconds"]),
                    "score": float(row["score"]),
                    "reason": row["reason"],
                }
                for row in cur.fetchall()
            ]
            if not highlights:
                continue
            cur.execute(
                "SELECT line_index, start_seconds, end_seconds, text FROM transcript_lines "
                "WHERE clip_id = %s ORDER BY line_index",
                (clip_id,),
            )
            lines = [
                {
                    "line_index": int(row["line_index"]),
                    "start_seconds": float(row["start_seconds"]),
                    "end_seconds": float(row["end_seconds"]),
                    "text": row["text"],
                }
                for row in cur.fetchall()
            ]
            clips.append(
                {
                    "clip_id": clip_id,
                    "original_filename": clip["original_filename"],
                    "duration_seconds": float(clip["duration_seconds"] or 0.0),
                    "content_category": clip["content_category"],
                    "content_category_source": clip["content_category_source"],
                    "highlights": highlights,
                    "transcript_lines": lines,
                }
            )
    return clips


def get_topic(topic_id, project_id) -> dict[str, Any] | None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, project_id, title, angle, hook, suggested_category, material_hint, "
            "reason, adopted_at FROM topics WHERE id = %s AND project_id = %s",
            (str(topic_id), str(project_id)),
        )
        row = cur.fetchone()
    return dict(row) if row is not None else None


def get_script_for_topic(topic_id) -> dict[str, Any] | None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, project_id, topic_id, content, created_at, updated_at FROM scripts "
            "WHERE topic_id = %s ORDER BY updated_at DESC LIMIT 1",
            (str(topic_id),),
        )
        row = cur.fetchone()
    return dict(row) if row is not None else None


def save_script(project_id, topic_id, content: str) -> str:
    """每个选题保留一条脚本：已有则覆盖内容，没有则新建。返回脚本 ID。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM scripts WHERE project_id = %s AND topic_id = %s "
            "ORDER BY updated_at DESC LIMIT 1",
            (str(project_id), str(topic_id)),
        )
        row = cur.fetchone()
        if row is not None:
            cur.execute(
                "UPDATE scripts SET content = %s, updated_at = now() WHERE id = %s RETURNING id",
                (content, str(row["id"])),
            )
            return str(cur.fetchone()["id"])
        cur.execute(
            "INSERT INTO scripts (project_id, topic_id, content) VALUES (%s, %s, %s) RETURNING id",
            (str(project_id), str(topic_id), content),
        )
        return str(cur.fetchone()["id"])


# ── 文案：口播脚本生成 / 字幕校对 ──


def fallback_script(topic: dict[str, Any]) -> str:
    """大模型不可用时的确定性口播脚本兜底（由选题字段拼出，保证工作不中断）。"""
    title = str(topic.get("title") or "中医养生").strip()
    parts: list[str] = []
    hook = str(topic.get("hook") or "").strip()
    if hook:
        parts.append(hook)
    angle = str(topic.get("angle") or "").strip()
    if angle:
        parts.append(f"今天从「{angle}」聊起。")
    parts.append(f"本期主题：{title}。")
    return "\n".join(parts)


def generate_script_content(
    topic: dict[str, Any], clips: list[dict[str, Any]], *, llm_factory=None
) -> tuple[str, bool]:
    """调用大模型（能力 director.script）生成口播脚本；失败返回确定性兜底。返回 (content, degraded)。"""
    fallback = fallback_script(topic)
    topic_summary = {
        "title": topic.get("title"),
        "angle": topic.get("angle"),
        "hook": topic.get("hook"),
        "suggested_category": topic.get("suggested_category"),
        "material_hint": topic.get("material_hint"),
        "reason": topic.get("reason"),
    }
    transcripts = [
        {
            "clip_id": clip["clip_id"],
            "lines": [
                {"start_seconds": line["start_seconds"], "end_seconds": line["end_seconds"], "text": line["text"]}
                for line in clip.get("transcript_lines", [])
            ],
        }
        for clip in clips
    ]
    result = call_agent_llm(
        agent=AgentType.DIRECTOR,
        node="script",
        prompt_version=prompts.SCRIPT_PROMPT_VERSION,
        system_prompt=prompts.SCRIPT_SYSTEM_PROMPT,
        user_prompt=prompts.SCRIPT_USER_PROMPT.format(
            topic_json=json.dumps(topic_summary, ensure_ascii=False),
            transcripts_json=json.dumps(transcripts, ensure_ascii=False),
        ),
        output_schema=ScriptOutput.model_json_schema(),
        fallback={"content": fallback},
        project_id=str(topic.get("project_id") or ""),
        llm_factory=llm_factory,
    )
    if result.degraded:
        return fallback, True
    content = result.data.get("content") if isinstance(result.data, dict) else None
    content = (content or "").strip()
    if not content:
        return fallback, True
    return content, False


def identity_transcript(clips: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    return {
        clip["clip_id"]: [
            {**line, "text": line["text"]} for line in clip.get("transcript_lines", [])
        ]
        for clip in clips
    }


def apply_proofread(
    clips: list[dict[str, Any]], result_data: Any
) -> dict[str, list[dict[str, Any]]]:
    """把字幕校对结果（只改文本）应用回各素材字幕行；未返回或空文本的行保持原样。"""
    mapping: dict[tuple[str, int], str] = {}
    if isinstance(result_data, dict):
        for entry in result_data.get("lines") or []:
            try:
                clip_id = str(entry["clip_id"])
                line_index = int(entry["line_index"])
                text = str(entry["text"]).strip()
            except (KeyError, TypeError, ValueError):
                continue
            if text:
                mapping[(clip_id, line_index)] = text
    corrected: dict[str, list[dict[str, Any]]] = {}
    for clip in clips:
        lines = []
        for line in clip.get("transcript_lines", []):
            text = mapping.get((clip["clip_id"], int(line["line_index"])), line["text"])
            lines.append({**line, "text": text})
        corrected[clip["clip_id"]] = lines
    return corrected


# ── 编排：确定性算法（不交给大模型） ──


def _keyword_relevance(text: str, keyword_chars: set[str]) -> float:
    if not text or not keyword_chars:
        return 0.0
    text_chars = set(text)
    if not text_chars:
        return 0.0
    return len(text_chars & keyword_chars) / len(text_chars)


def _candidate_order(base: list[dict[str, Any]], candidate_index: int) -> list[dict[str, Any]]:
    """为每个候选生成不同的选段顺序（组合 / 顺序有差异）。"""
    if candidate_index == 0 or len(base) <= 1:
        return list(base)
    offset = candidate_index % len(base)
    order = base[offset:] + base[:offset]
    if candidate_index % 3 == 2:
        order = list(reversed(order))
    return order


def arrange_drafts(
    *,
    clips: list[dict[str, Any]],
    corrected_transcript: dict[str, list[dict[str, Any]]],
    target_duration: int,
    candidate_count: int,
    topic: dict[str, Any] | None = None,
    script_content: str | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """确定性编排：依据高光选段、字幕与分类，为每个候选拼出尽量接近目标时长的草稿。"""
    keyword_text = " ".join(
        filter(
            None,
            [
                (topic or {}).get("title"),
                (topic or {}).get("hook"),
                (topic or {}).get("angle"),
                script_content,
            ],
        )
    )
    keyword_chars = {ch for ch in str(keyword_text) if "\u4e00" <= ch <= "\u9fff" or ch.isalnum()}

    pool: list[dict[str, Any]] = []
    for clip in clips:
        lines = corrected_transcript.get(clip["clip_id"], clip.get("transcript_lines", []))
        for highlight in clip.get("highlights", []):
            start = float(highlight["start_seconds"])
            end = float(highlight["end_seconds"])
            if end <= start:
                continue
            text = "".join(
                line["text"]
                for line in lines
                if _overlap(line["start_seconds"], line["end_seconds"], start, end) > 0
            )
            relevance = _keyword_relevance(text, keyword_chars)
            effective_score = float(highlight["score"]) * (1.0 + 0.5 * relevance)
            pool.append(
                {
                    "clip_id": clip["clip_id"],
                    "start_seconds": start,
                    "end_seconds": end,
                    "score": float(highlight["score"]),
                    "effective_score": round(effective_score, 3),
                    "text": text,
                    "category": clip["content_category"],
                    "category_source": clip["content_category_source"],
                    "transcript_lines": lines,
                }
            )
    if not pool:
        raise RuntimeError("项目还没有可用的视频分析结果（高光选段），请先完成素材分析")

    base_order = sorted(
        pool, key=lambda seg: (-seg["effective_score"], seg["start_seconds"], seg["clip_id"])
    )
    drafts: list[dict[str, Any]] = []
    warnings: list[str] = []

    for candidate_index in range(candidate_count):
        order = _candidate_order(base_order, candidate_index)
        selected: list[dict[str, Any]] = []
        used_keys: set[tuple[str, float, float]] = set()
        total = 0.0

        def overlaps_selected(seg: dict[str, Any]) -> bool:
            duration = seg["end_seconds"] - seg["start_seconds"]
            return any(
                chosen["clip_id"] == seg["clip_id"]
                and _overlap(
                    chosen["start_seconds"], chosen["end_seconds"], seg["start_seconds"], seg["end_seconds"]
                )
                > 0.5 * duration
                for chosen in selected
            )

        for seg in order:
            seg_duration = seg["end_seconds"] - seg["start_seconds"]
            if seg_duration <= 0:
                continue
            key = (seg["clip_id"], seg["start_seconds"], seg["end_seconds"])
            if key in used_keys or overlaps_selected(seg):
                continue
            remaining = target_duration - total
            if remaining <= 0:
                break
            if seg_duration <= remaining + 1.0:
                take = seg_duration
            elif remaining >= MIN_SEGMENT_SECONDS:
                take = remaining
            else:
                continue
            if take < min(MIN_SEGMENT_SECONDS, seg_duration):
                continue
            chosen = dict(seg)
            chosen["end_seconds"] = round(seg["start_seconds"] + take, 3)
            selected.append(chosen)
            used_keys.add(key)
            total += take
            if total >= target_duration - 1.0:
                break

        if total < target_duration - 1.0:
            # 素材总长不足：取全部可用选段（不裁剪），并给出提示
            for seg in order:
                key = (seg["clip_id"], seg["start_seconds"], seg["end_seconds"])
                if key in used_keys or overlaps_selected(seg):
                    continue
                chosen = dict(seg)
                selected.append(chosen)
                used_keys.add(key)
                total += chosen["end_seconds"] - chosen["start_seconds"]
            if total < target_duration - 1.0:
                warnings.append(
                    f"素材总长不足，已使用全部可用选段（成片时长 {round(total, 1)} 秒）"
                )

        if not selected:
            first = dict(order[0])
            selected = [first]
            total = first["end_seconds"] - first["start_seconds"]

        # 选段 + 字幕（按选段裁剪对齐到成片时间轴；跨边界拆分，<0.2 秒碎片丢弃）
        segments_out: list[dict[str, Any]] = []
        subtitles: list[dict[str, Any]] = []
        offset = 0.0
        for seg in selected:
            seg_duration = seg["end_seconds"] - seg["start_seconds"]
            for line in seg["transcript_lines"]:
                inter_start = max(line["start_seconds"], seg["start_seconds"])
                inter_end = min(line["end_seconds"], seg["end_seconds"])
                if inter_end - inter_start < MIN_SUBTITLE_SECONDS:
                    continue
                subtitles.append(
                    {
                        "start_seconds": round(offset + inter_start - seg["start_seconds"], 3),
                        "end_seconds": round(offset + inter_end - seg["start_seconds"], 3),
                        "text": line["text"],
                        "clip_id": seg["clip_id"],
                        "line_index": int(line["line_index"]),
                        "source_start_seconds": round(inter_start, 3),
                        "source_end_seconds": round(inter_end, 3),
                    }
                )
            segments_out.append(
                {
                    "clip_id": seg["clip_id"],
                    "source_start_seconds": round(seg["start_seconds"], 3),
                    "source_end_seconds": round(seg["end_seconds"], 3),
                }
            )
            offset += seg_duration
        subtitles.sort(key=lambda item: (item["start_seconds"], item["end_seconds"]))

        # 内容分类聚合：选段总时长占比最高；平票保守取「知识科普」
        duration_by_category: dict[str, float] = {}
        sources_by_category: dict[str, set[str]] = {}
        for seg in selected:
            category = seg["category"] if seg["category"] in CATEGORIES else "知识科普"
            duration_by_category[category] = duration_by_category.get(category, 0.0) + (
                seg["end_seconds"] - seg["start_seconds"]
            )
            sources_by_category.setdefault(category, set()).add(
                seg["category_source"] or "fallback"
            )
        max_duration = max(duration_by_category.values())
        winners = sorted(
            cat for cat, dur in duration_by_category.items() if abs(dur - max_duration) < 1e-9
        )
        content_category = winners[0] if len(winners) == 1 else "知识科普"
        sources = sources_by_category.get(content_category, set())
        if not sources:
            category_source = "fallback"
        elif sources == {"manual"}:
            category_source = "manual"
        elif "fallback" in sources:
            category_source = "fallback"
        else:
            category_source = "llm"

        drafts.append(
            {
                "segments": segments_out,
                "subtitles": subtitles,
                "content_category": content_category,
                "category_source": category_source,
                "includes_disclaimer": content_category == "知识科普",
                "total_duration_seconds": round(offset, 3),
            }
        )

    warning = warnings[0] if warnings else None
    return drafts, warning


# ── 落库 ──


def save_drafts(project_id, drafts: list[dict[str, Any]], *, target_duration_seconds: int) -> list[str]:
    """重新生成候选：替换项目下旧草稿，写入新草稿、选段与字幕。返回新草稿 ID 列表。"""
    saved_ids: list[str] = []
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM drafts WHERE project_id = %s", (str(project_id),))
        for index, draft in enumerate(drafts):
            cur.execute(
                "INSERT INTO drafts (project_id, title, target_duration_seconds, content_category, "
                "category_source, includes_disclaimer) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (
                    str(project_id),
                    f"候选 {index + 1}",
                    target_duration_seconds,
                    draft["content_category"],
                    draft["category_source"],
                    draft["includes_disclaimer"],
                ),
            )
            draft_id = str(cur.fetchone()["id"])
            for order_index, segment in enumerate(draft["segments"]):
                cur.execute(
                    "INSERT INTO draft_segments (draft_id, clip_id, order_index, "
                    "source_start_seconds, source_end_seconds) VALUES (%s, %s, %s, %s, %s)",
                    (
                        draft_id,
                        segment["clip_id"],
                        order_index,
                        segment["source_start_seconds"],
                        segment["source_end_seconds"],
                    ),
                )
            for order_index, subtitle in enumerate(draft["subtitles"]):
                cur.execute(
                    "INSERT INTO draft_subtitles (draft_id, order_index, start_seconds, end_seconds, text, "
                    "source_clip_id, source_line_index, source_start_seconds, source_end_seconds) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        draft_id,
                        order_index,
                        subtitle["start_seconds"],
                        subtitle["end_seconds"],
                        subtitle["text"],
                        subtitle.get("clip_id"),
                        subtitle.get("line_index"),
                        subtitle.get("source_start_seconds"),
                        subtitle.get("source_end_seconds"),
                    ),
                )
            saved_ids.append(draft_id)
    return saved_ids
