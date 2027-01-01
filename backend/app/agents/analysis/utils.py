"""视频分析 agent 本地工具：候选片段构造、启发式高光兜底、关键帧 ImageInput、结果落库。"""

from pathlib import Path
from typing import Any

from app.agents.analysis.state import CATEGORIES
from app.core.llmfactory import ImageInput
from app.db.connection import open_connection

CANDIDATE_LINE_GAP_SECONDS = 0.6


def _overlap(start: float, end: float, other_start: float, other_end: float) -> float:
    return max(0.0, min(end, other_end) - max(start, other_start))


def build_candidates(
    shots: list[dict[str, Any]],
    transcript_lines: list[dict[str, Any]],
    duration_seconds: float,
) -> list[dict[str, Any]]:
    """由镜头 + 转写字幕构造候选片段：同一镜头内相邻字幕行（间隔 <=0.6s）合并为一个候选；无口播镜头整段作为候选。"""
    candidates: list[dict[str, Any]] = []
    lines_sorted = sorted(transcript_lines, key=lambda line: line["start_seconds"])
    for shot in shots or [{"shot_index": 0, "start_seconds": 0.0, "end_seconds": duration_seconds}]:
        shot_start = float(shot["start_seconds"])
        shot_end = float(shot["end_seconds"])
        shot_lines = [
            line
            for line in lines_sorted
            if _overlap(line["start_seconds"], line["end_seconds"], shot_start, shot_end) > 0
        ]
        if not shot_lines:
            if shot_end > shot_start:
                candidates.append(
                    {"start_seconds": shot_start, "end_seconds": shot_end, "text": ""}
                )
            continue
        group_start = float(shot_lines[0]["start_seconds"])
        group_end = float(shot_lines[0]["end_seconds"])
        group_texts = [shot_lines[0]["text"]]
        for line in shot_lines[1:]:
            line_start = float(line["start_seconds"])
            if line_start - group_end <= CANDIDATE_LINE_GAP_SECONDS:
                group_end = max(group_end, float(line["end_seconds"]))
                group_texts.append(line["text"])
            else:
                candidates.append(
                    {
                        "start_seconds": max(group_start, shot_start),
                        "end_seconds": min(group_end, shot_end),
                        "text": "".join(group_texts),
                    }
                )
                group_start = line_start
                group_end = float(line["end_seconds"])
                group_texts = [line["text"]]
        candidates.append(
            {
                "start_seconds": max(group_start, shot_start),
                "end_seconds": min(group_end, shot_end),
                "text": "".join(group_texts),
            }
        )
    if not candidates and duration_seconds > 0:
        candidates.append({"start_seconds": 0.0, "end_seconds": duration_seconds, "text": ""})
    return [c for c in candidates if c["end_seconds"] > c["start_seconds"]]


def heuristic_highlights(
    clip_id: str,
    candidates: list[dict[str, Any]],
    transcript_lines: list[dict[str, Any]],
    silences: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """本地启发式确定性高光评分：语音密度、有声占比（音量 / 静音）、片段时长、口播变化频率的加权评分。"""
    items: list[dict[str, Any]] = []
    for candidate in candidates:
        start = float(candidate["start_seconds"])
        end = float(candidate["end_seconds"])
        duration = end - start
        if duration <= 0:
            continue
        lines_in = [
            line
            for line in transcript_lines
            if _overlap(line["start_seconds"], line["end_seconds"], start, end) > 0
        ]
        chars = sum(len(line["text"]) for line in lines_in)
        speech_density = min(1.0, (chars / duration) / 4.0)
        silence_seconds = sum(
            _overlap(s["start_seconds"], s["end_seconds"], start, end) for s in silences
        )
        silence_ratio = min(1.0, silence_seconds / duration)
        voice_activity = 1.0 - silence_ratio
        duration_factor = min(1.0, duration / 8.0)
        change_rate = min(1.0, (len(lines_in) / duration) / 0.5)
        score = round(
            100.0
            * (
                0.4 * speech_density
                + 0.3 * voice_activity
                + 0.2 * duration_factor
                + 0.1 * change_rate
            ),
            3,
        )
        items.append(
            {
                "clip_id": clip_id,
                "start_seconds": round(start, 3),
                "end_seconds": round(end, 3),
                "score": score,
                "reason": (
                    f"启发式评分：语音密度 {speech_density:.2f}、有声占比 {voice_activity:.2f}、"
                    f"片段时长 {duration:.1f}s、口播变化 {change_rate:.2f}"
                ),
            }
        )
    items.sort(key=lambda item: (-item["score"], item["start_seconds"]))
    return items


def normalize_highlight_items(
    raw_items: Any, clip_id: str, duration_seconds: float
) -> list[dict[str, Any]] | None:
    """对大模型返回的高光选段做语义校验与归一化；不合法返回 None（触发启发式兜底）。"""
    if not isinstance(raw_items, list) or not raw_items:
        return None
    normalized: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            return None
        try:
            start = float(item["start_seconds"])
            end = float(item["end_seconds"])
            score = float(item["score"])
        except (KeyError, TypeError, ValueError):
            return None
        if start < 0 or end <= start or start >= duration_seconds + 0.5 or score < 0 or score > 100:
            return None
        end = min(end, duration_seconds)
        if end <= start:
            return None
        normalized.append(
            {
                "clip_id": clip_id,
                "start_seconds": round(start, 3),
                "end_seconds": round(end, 3),
                "score": round(score, 3),
                "reason": str(item.get("reason") or ""),
            }
        )
    normalized.sort(key=lambda item: (-item["score"], item["start_seconds"]))
    return normalized


def keyframe_image_input(keyframe: dict[str, Any]) -> ImageInput:
    """关键帧 -> 大模型输入 ImageInput（仅引用 / 哈希进调用记录，字节只用于出站请求）。"""
    return ImageInput(
        ref=keyframe["ref"],
        sha256=keyframe["sha256"],
        jpeg_bytes=Path(keyframe["file_path"]).read_bytes(),
    )


def save_analysis_results(state: dict[str, Any]) -> None:
    """save 节点：结果写入业务表（字幕行 / 镜头 / 静音 / 高光 / 分类与来源）；手动改过的分类不被覆盖。"""
    clip_id = state["clip_id"]
    project_id = state["project_id"]
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT content_category, content_category_source FROM source_clips WHERE id = %s FOR UPDATE",
            (clip_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise RuntimeError(f"素材不存在：{clip_id}")
        keep_manual = (
            row["content_category_source"] == "manual" and bool(row["content_category"])
        )

        cur.execute("DELETE FROM transcript_lines WHERE clip_id = %s", (clip_id,))
        cur.execute("DELETE FROM clip_shots WHERE clip_id = %s", (clip_id,))
        cur.execute("DELETE FROM clip_silences WHERE clip_id = %s", (clip_id,))
        cur.execute("DELETE FROM clip_highlights WHERE clip_id = %s", (clip_id,))

        for line in state.get("transcript_lines", []):
            cur.execute(
                "INSERT INTO transcript_lines (clip_id, line_index, start_seconds, end_seconds, text) "
                "VALUES (%s, %s, %s, %s, %s)",
                (
                    clip_id,
                    line["line_index"],
                    line["start_seconds"],
                    line["end_seconds"],
                    line["text"],
                ),
            )
        for shot in state.get("shots", []):
            cur.execute(
                "INSERT INTO clip_shots (clip_id, shot_index, start_seconds, end_seconds) "
                "VALUES (%s, %s, %s, %s)",
                (
                    clip_id,
                    shot["shot_index"],
                    shot["start_seconds"],
                    shot["end_seconds"],
                ),
            )
        for silence in state.get("silences", []):
            cur.execute(
                "INSERT INTO clip_silences (clip_id, start_seconds, end_seconds) VALUES (%s, %s, %s)",
                (clip_id, silence["start_seconds"], silence["end_seconds"]),
            )
        source = state.get("highlight_source", "heuristic")
        for highlight in state.get("highlights", []):
            cur.execute(
                "INSERT INTO clip_highlights "
                "(project_id, clip_id, start_seconds, end_seconds, score, reason, source) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    project_id,
                    clip_id,
                    highlight["start_seconds"],
                    highlight["end_seconds"],
                    highlight["score"],
                    highlight.get("reason"),
                    source if source in ("llm", "heuristic") else "heuristic",
                ),
            )

        if keep_manual:
            cur.execute(
                "UPDATE source_clips SET analysis_status = 'succeeded', updated_at = now() WHERE id = %s",
                (clip_id,),
            )
        else:
            category = state.get("content_category")
            category_source = state.get("content_category_source")
            if category not in CATEGORIES:
                category, category_source = "知识科普", "fallback"
            cur.execute(
                "UPDATE source_clips SET content_category = %s, content_category_source = %s, "
                "analysis_status = 'succeeded', updated_at = now() WHERE id = %s",
                (category, category_source, clip_id),
            )
