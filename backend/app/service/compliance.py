"""合规审查与科普提示语（ticket 09）。

- 可编辑种子违禁词库（默认 backend/app/resources/compliance_lexicon.json，每次审查实时读取）；
- 匹配前归一化预处理：NFKC 全半角统一、去空白与标点、繁转简、同音 / 谐音（拼音）与跳字匹配；
- 命中分风险等级：forbidden（禁止类）/ warning（提示类）；
- 导出前（及手动触发）对草稿最终字幕文本做审查，命中需修改或显式确认（确认持久化在 drafts.compliance_acknowledged_at）。
"""

import json
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.core.exceptions import AppError

DISCLAIMER_TEXT = (
    "本内容为知识科普，由 AI 辅助生成，可能存在错误，请注意甄别；如有不适，请尽快就医。"
)

RISK_FORBIDDEN = "forbidden"
RISK_WARNING = "warning"
RISK_LABELS = {RISK_FORBIDDEN: "禁止类", RISK_WARNING: "提示类"}
RISK_LEVELS = (RISK_FORBIDDEN, RISK_WARNING)
MAX_SKIP_CHARS = 1

# 常见繁体 -> 简体映射（覆盖词库常用字与常见异体写法；可按需扩展）
TRAD_TO_SIMP = str.maketrans(
    {
        "藥": "药",
        "癒": "愈",
        "療": "疗",
        "醫": "医",
        "證": "证",
        "斷": "断",
        "復": "复",
        "發": "发",
        "絕": "绝",
        "對": "对",
        "無": "无",
        "頂": "顶",
        "級": "级",
        "國": "国",
        "際": "际",
        "萬": "万",
        "劑": "剂",
        "體": "体",
        "驗": "验",
        "調": "调",
        "經": "经",
        "養": "养",
        "氣": "气",
        "濕": "湿",
        "風": "风",
        "獨": "独",
        "純": "纯",
        "這": "这",
        "個": "个",
        "為": "为",
        "與": "与",
        "會": "会",
        "後": "后",
        "裡": "里",
        "發": "发",
        "種": "种",
        "讓": "让",
        "從": "从",
        "專": "专",
        "業": "业",
        "門": "门",
        "問": "问",
        "題": "题",
        "關": "关",
        "鍵": "键",
        "實": "实",
        "現": "现",
        "達": "达",
        "環": "环",
        "節": "节",
        "變": "变",
        "化": "化",
        "結": "结",
        "構": "构",
        "網": "网",
        "絡": "络",
        "線": "线",
        "動": "动",
        "靜": "静",
        "脈": "脉",
        "腦": "脑",
        "腎": "肾",
        "臟": "脏",
        "腑": "腑",
        "虛": "虚",
        "補": "补",
        "瀉": "泻",
        "針": "针",
        "灸": "灸",
        "湯": "汤",
        "顆": "颗",
        "種": "种",
        "價": "价",
        "錢": "钱",
        "買": "买",
        "賣": "卖",
        "優": "优",
        "惠": "惠",
        "贈": "赠",
        "試": "试",
        "體": "体",
        "驗": "验",
    }
)


def _is_cjk(char: str) -> bool:
    return "\u4e00" <= char <= "\u9fff"


@lru_cache(maxsize=4096)
def _char_pinyin(char: str) -> str:
    if not _is_cjk(char):
        return char.lower()
    from pypinyin import lazy_pinyin

    parts = lazy_pinyin(char)
    return parts[0].lower() if parts else char


def normalize_text(text: str) -> str:
    """匹配前归一化：NFKC 全半角统一 → 繁转简 → 小写 → 去空白 / 标点 / 符号。"""
    normalized_chars: list[str] = []
    for char in unicodedata.normalize("NFKC", text or ""):
        char = char.translate(TRAD_TO_SIMP).lower()
        category = unicodedata.category(char)
        if category[0] in ("P", "Z", "C", "S") or char.isspace():
            continue
        normalized_chars.append(char)
    return "".join(normalized_chars)


def load_lexicon(path: Path | None = None) -> dict[str, list[str]]:
    """读取可编辑违禁词库文件；文件不存在或格式非法时报明确错误。"""
    lexicon_path = Path(path) if path is not None else get_settings().compliance_lexicon_path
    if not lexicon_path.exists():
        raise AppError("lexicon_missing", f"违禁词库文件不存在：{lexicon_path}", 500)
    try:
        data = json.loads(lexicon_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AppError("lexicon_invalid", f"违禁词库文件无法解析：{exc}", 500) from exc
    if not isinstance(data, dict):
        raise AppError("lexicon_invalid", "违禁词库文件格式应为 JSON 对象", 500)
    lexicon: dict[str, list[str]] = {}
    for risk_level in RISK_LEVELS:
        terms = data.get(risk_level, [])
        if not isinstance(terms, list) or not all(isinstance(term, str) for term in terms):
            raise AppError("lexicon_invalid", f"违禁词库 {risk_level} 应为字符串列表", 500)
        lexicon[risk_level] = [term.strip() for term in terms if term.strip()]
    return lexicon


def _fuzzy_skip_match(chars: list[str], term_chars: list[str], max_skip: int) -> tuple[int, int] | None:
    """跳字匹配：词库词的字符按顺序出现，相邻两字之间最多跳过 max_skip 个字符。"""
    if not term_chars:
        return None
    for start in range(len(chars)):
        if chars[start] != term_chars[0]:
            continue
        position = start + 1
        matched = True
        for term_char in term_chars[1:]:
            found = -1
            for candidate in range(position, min(len(chars), position + 1 + max_skip)):
                if chars[candidate] == term_char:
                    found = candidate
                    break
            if found < 0:
                matched = False
                break
            position = found + 1
        if matched:
            return start, position
    return None


def check_text(
    text: str,
    lexicon: dict[str, list[str]],
    *,
    subtitle_index: int,
    start_seconds: float,
    end_seconds: float,
) -> list[dict[str, Any]]:
    """对单条字幕文本做违禁词 / 敏感词匹配，返回命中项列表。"""
    normalized = normalize_text(text)
    if not normalized:
        return []
    chars = list(normalized)
    pinyin_chars = [_char_pinyin(char) for char in chars]
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add_hit(term: str, risk_level: str, matched_text: str) -> None:
        key = (term, risk_level)
        if key in seen:
            return
        seen.add(key)
        hits.append(
            {
                "term": term,
                "risk_level": risk_level,
                "risk_label": RISK_LABELS[risk_level],
                "subtitle_index": subtitle_index,
                "start_seconds": start_seconds,
                "end_seconds": end_seconds,
                "matched_text": matched_text,
            }
        )

    for risk_level in RISK_LEVELS:
        for term in lexicon.get(risk_level, []):
            normalized_term = normalize_text(term)
            if not normalized_term:
                continue
            # 1) 归一化后直接子串匹配（覆盖全半角、空白、标点、繁简差异）
            index = normalized.find(normalized_term)
            while index >= 0:
                add_hit(term, risk_level, normalized[index : index + len(normalized_term)])
                index = normalized.find(normalized_term, index + 1)
            if any(key[0] == term and key[1] == risk_level for key in seen):
                continue
            # 2) 跳字匹配（如「根啊治」）
            if len(normalized_term) >= 2:
                span = _fuzzy_skip_match(chars, list(normalized_term), MAX_SKIP_CHARS)
                if span is not None:
                    add_hit(term, risk_level, normalized[span[0] : span[1]])
                    continue
            # 3) 同音 / 谐音匹配（拼音一致，如「包豪」→「包好」）
            if any(_is_cjk(char) for char in normalized_term):
                term_pinyin = [_char_pinyin(char) for char in normalized_term]
                window_size = len(term_pinyin)
                for start in range(0, len(chars) - window_size + 1):
                    if pinyin_chars[start : start + window_size] == term_pinyin:
                        add_hit(term, risk_level, normalized[start : start + window_size])
                        break
    hits.sort(key=lambda item: (item["subtitle_index"], item["start_seconds"], item["term"]))
    return hits


def check_draft_compliance(draft_id) -> dict[str, Any]:
    """对草稿最终字幕文本做合规审查，结合确认状态返回能否导出与科普提示语。"""
    from app.db.connection import open_connection
    from app.service import drafts as draft_service

    draft = draft_service.get_draft(draft_id)
    lexicon = load_lexicon()
    hits: list[dict[str, Any]] = []
    for index, subtitle in enumerate(draft["subtitles"]):
        hits.extend(
            check_text(
                subtitle["text"],
                lexicon,
                subtitle_index=index,
                start_seconds=subtitle["start_seconds"],
                end_seconds=subtitle["end_seconds"],
            )
        )
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT compliance_acknowledged_at FROM drafts WHERE id = %s", (str(draft_id),)
        )
        row = cur.fetchone()
    acknowledged = bool(row and row["compliance_acknowledged_at"])
    requires_ack = len(hits) > 0
    return {
        "draft_id": str(draft_id),
        "hits": hits,
        "requires_ack": requires_ack,
        "acknowledged": acknowledged,
        "can_export": (not requires_ack) or acknowledged,
        "includes_disclaimer": bool(draft["includes_disclaimer"]),
        "disclaimer_text": DISCLAIMER_TEXT if draft["includes_disclaimer"] else None,
    }


def acknowledge_draft_compliance(draft_id) -> dict[str, Any]:
    """用户显式确认命中项：确认状态持久化（草稿内容再改动时重置）。"""
    from app.db.connection import open_connection
    from app.service import drafts as draft_service

    draft_service.get_draft(draft_id)  # 不存在时 404
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE drafts SET compliance_acknowledged_at = now(), updated_at = now() "
            "WHERE id = %s",
            (str(draft_id),),
        )
    return check_draft_compliance(draft_id)
