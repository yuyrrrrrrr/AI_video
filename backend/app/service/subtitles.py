"""字幕断句规则（ticket 04）：把 ASR 段落整理成适合 9:16 短视频的字幕行。

规则：
- 每行最多 max_chars 个中文字符（默认 16）；
- 优先在标点或 >= pause_break_seconds 的停顿处断句；
- 单行时长 min_duration_seconds–max_duration_seconds（默认 0.8–6 秒）；
- 过短的相邻行合并、过长的行再切；< min_fragment_seconds（0.2 秒）的碎片丢弃。
"""

import re
from dataclasses import dataclass

from app.service.asr import AsrSegment

_BREAK_PUNCTUATION = "，,。.；;！!？?、：:"
_TRAILING_SOFT_PUNCT = "，,、：:；;"
_SENTENCE_END = "。.！!？?"


@dataclass(frozen=True)
class SubtitleLine:
    start_seconds: float
    end_seconds: float
    text: str


def _split_text_by_punctuation(text: str) -> list[str]:
    """按标点切分为句子片段，标点跟在片段末尾。"""
    parts: list[str] = []
    current = ""
    for char in text.strip():
        current += char
        if char in _BREAK_PUNCTUATION:
            parts.append(current.strip())
            current = ""
    if current.strip():
        parts.append(current.strip())
    return [part for part in parts if part]


def _hard_split(text: str, max_chars: int) -> list[str]:
    return [text[i : i + max_chars] for i in range(0, len(text), max_chars)]


def _chunk_clauses(clauses: list[str], max_chars: int) -> list[str]:
    """把句子片段按 max_chars 装箱；单片段超长时按字数硬切。"""
    chunks: list[str] = []
    current = ""
    for clause in clauses:
        if len(clause) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_hard_split(clause, max_chars))
            continue
        if current and len(current) + len(clause) > max_chars:
            chunks.append(current)
            current = clause
        else:
            current += clause
    if current:
        chunks.append(current)
    return chunks


def _distribute_times(start: float, end: float, chunks: list[str]) -> list[tuple[float, float, str]]:
    """按字符数比例把整段时长分配给各 chunk。"""
    total_chars = sum(max(len(c), 1) for c in chunks) or 1
    duration = end - start
    result: list[tuple[float, float, str]] = []
    cursor = start
    for i, chunk in enumerate(chunks):
        if i == len(chunks) - 1:
            chunk_end = end
        else:
            chunk_end = cursor + duration * max(len(chunk), 1) / total_chars
        result.append((cursor, chunk_end, chunk))
        cursor = chunk_end
    return result


def _split_long_lines(
    lines: list[tuple[float, float, str]], max_chars: int, max_duration: float
) -> list[tuple[float, float, str]]:
    """把超过时长上限的行继续按字符/标点拆分。"""
    result: list[tuple[float, float, str]] = []
    for start, end, text in lines:
        duration = end - start
        if duration <= max_duration:
            result.append((start, end, text))
            continue
        pieces = _chunk_clauses(_split_text_by_punctuation(text), max_chars)
        if len(pieces) == 1 and len(text) > 1:
            # 标点不足以拆分时长：按字数切成足够段数
            needed = max(2, int(duration // max_duration) + 1)
            size = max(1, -(-len(text) // needed))
            pieces = _hard_split(text, size)
        result.extend(_distribute_times(start, end, pieces))
    return result


def build_subtitle_lines(
    segments: list[AsrSegment],
    *,
    max_chars: int = 16,
    min_duration: float = 0.8,
    max_duration: float = 6.0,
    pause_break: float = 0.3,
    min_fragment: float = 0.2,
) -> list[SubtitleLine]:
    """把 ASR 段落转为字幕行：断句、按停顿分段、合并过短、拆分过长、丢弃碎片。"""
    cleaned = [
        seg for seg in segments if seg.end_seconds > seg.start_seconds and seg.text.strip()
    ]
    cleaned.sort(key=lambda seg: seg.start_seconds)

    # 1) 每个 ASR 段落内部按标点 + 字数装箱，按字符比例分配时间
    raw_lines: list[tuple[float, float, str]] = []
    for seg in cleaned:
        chunks = _chunk_clauses(_split_text_by_punctuation(seg.text), max_chars)
        raw_lines.extend(_distribute_times(seg.start_seconds, seg.end_seconds, chunks))

    # 2) 超长时长的行继续拆分
    split_lines = _split_long_lines(raw_lines, max_chars, max_duration)

    # 3) 相邻行合并：停顿 < pause_break、合起来不超字数与时长上限，且至少一行偏短
    merged: list[tuple[float, float, str]] = []
    for start, end, text in split_lines:
        if merged:
            prev_start, prev_end, prev_text = merged[-1]
            gap = start - prev_end
            combined_text = prev_text + text
            combined_duration = end - prev_start
            short_enough = (
                prev_end - prev_start < min_duration or end - start < min_duration
            )
            if (
                gap < pause_break
                and len(combined_text) <= max_chars
                and combined_duration <= max_duration
                and short_enough
            ):
                merged[-1] = (prev_start, end, combined_text)
                continue
        merged.append((start, end, text))

    # 4) 丢弃 < min_fragment 的碎片
    final = [
        SubtitleLine(start_seconds=round(s, 3), end_seconds=round(e, 3), text=t.strip())
        for s, e, t in merged
        if (e - s) >= min_fragment and t.strip()
    ]
    return final
