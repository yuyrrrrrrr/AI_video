"""真实 ASR 适配器契约测试（默认 FunASR / 可选 faster-whisper）。

需要：
- 安装对应依赖（FunASR 需要 torch/funasr；可选 faster-whisper）；
- 通过环境变量 AI_VIDEOS_TEST_SPEECH_AUDIO 提供一段中文普通话短音频夹具（16k 单声道 WAV 或视频）。

条件不满足时跳过，不阻塞常规测试。
"""

import os
from pathlib import Path

import pytest

from app.service.asr import FasterWhisperAdapter, FunAsrAdapter


def _speech_fixture() -> Path:
    raw = os.environ.get("AI_VIDEOS_TEST_SPEECH_AUDIO")
    if not raw or not Path(raw).exists():
        pytest.skip("未提供中文语音夹具（设置 AI_VIDEOS_TEST_SPEECH_AUDIO 指向音频文件）")
    return Path(raw)


def _assert_segments_valid(segments) -> str:
    assert segments, "ASR 未产出任何字幕片段"
    for seg in segments:
        assert seg.end_seconds > seg.start_seconds >= 0
        assert seg.text.strip()
    return "".join(seg.text.strip() for seg in segments)


def test_funasr_adapter_contract():
    pytest.importorskip("funasr")
    audio = _speech_fixture()
    segments = FunAsrAdapter(hotwords="艾灸,拔罐,推拿").transcribe(audio)
    joined = _assert_segments_valid(segments)
    assert any("\u4e00" <= ch <= "\u9fff" for ch in joined), "应输出中文"
    assert any(mark in joined for mark in "，。！？"), "应带中文标点"


def test_faster_whisper_adapter_contract():
    pytest.importorskip("faster_whisper")
    audio = _speech_fixture()
    model_size = os.environ.get("AI_VIDEOS_TEST_WHISPER_MODEL", "small")
    segments = FasterWhisperAdapter(model_size=model_size).transcribe(audio)
    joined = _assert_segments_valid(segments)
    assert any("\u4e00" <= ch <= "\u9fff" for ch in joined), "应输出简体中文"
    assert any(mark in joined for mark in "，。！？"), "应带中文标点"
