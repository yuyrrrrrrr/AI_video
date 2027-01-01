"""ASR 端口与适配器（ticket 04）：默认 FunASR（Paraformer-zh + fsmn-vad），可切换 faster-whisper。"""

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.config import get_settings


class AsrError(Exception):
    """ASR 处理失败。"""


class AsrUnavailableError(AsrError):
    """ASR 依赖（funasr / faster-whisper）未安装。"""


@dataclass(frozen=True)
class AsrSegment:
    start_seconds: float
    end_seconds: float
    text: str


class AsrPort(Protocol):
    def transcribe(self, wav_path: Path) -> list[AsrSegment]: ...


class FunAsrAdapter:
    """默认 ASR：FunASR Paraformer-zh + fsmn-vad + 中医热词。"""

    def __init__(self, hotwords: str = "", model: str = "paraformer-zh") -> None:
        try:
            from funasr import AutoModel
        except ImportError as exc:
            raise AsrUnavailableError("未安装 FunASR（pip install funasr）") from exc
        self._hotwords = hotwords
        try:
            self._model = AutoModel(
                model=model,
                vad_model="fsmn-vad",
                vad_kwargs={"max_single_segment_time": 30000},
                disable_update=True,
            )
        except Exception as exc:
            raise AsrError(f"加载 FunASR 模型失败：{exc}") from exc

    def transcribe(self, wav_path: Path) -> list[AsrSegment]:
        try:
            result = self._model.generate(
                input=str(wav_path), hotword=self._hotwords or None
            )
        except Exception as exc:
            raise AsrError(f"FunASR 转写失败：{exc}") from exc

        segments: list[AsrSegment] = []
        for item in result or []:
            sentence_info = item.get("sentence_info")
            if sentence_info:
                for sentence in sentence_info:
                    text = (sentence.get("text") or "").strip()
                    if not text:
                        continue
                    segments.append(
                        AsrSegment(
                            start_seconds=float(sentence.get("start", 0)) / 1000.0,
                            end_seconds=float(sentence.get("end", 0)) / 1000.0,
                            text=text,
                        )
                    )
                continue
            text = (item.get("text") or "").strip()
            timestamps = item.get("timestamp") or []
            if text and timestamps:
                start = float(timestamps[0][0]) / 1000.0
                end = float(timestamps[-1][1]) / 1000.0
                segments.append(AsrSegment(start_seconds=start, end_seconds=end, text=text))
        return segments


class FasterWhisperAdapter:
    """可选 ASR：faster-whisper（简体 initial_prompt 约束 + VAD）。"""

    def __init__(
        self,
        model_size: str = "small",
        initial_prompt: str = "以下是普通话简体中文的科普讲解，使用简体字和标点。",
    ) -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise AsrUnavailableError("未安装 faster-whisper（pip install faster-whisper）") from exc
        self._initial_prompt = initial_prompt
        try:
            self._model = WhisperModel(model_size, device="cpu", compute_type="int8")
        except Exception as exc:
            raise AsrError(f"加载 faster-whisper 模型失败：{exc}") from exc

    def transcribe(self, wav_path: Path) -> list[AsrSegment]:
        try:
            segments, _info = self._model.transcribe(
                str(wav_path),
                language="zh",
                vad_filter=True,
                initial_prompt=self._initial_prompt,
            )
            result: list[AsrSegment] = []
            for seg in segments:
                text = (seg.text or "").strip()
                if text:
                    result.append(AsrSegment(float(seg.start), float(seg.end), text))
            return result
        except Exception as exc:
            raise AsrError(f"faster-whisper 转写失败：{exc}") from exc


def get_asr_adapter(backend: str | None = None) -> AsrPort:
    settings = get_settings()
    chosen = backend or settings.asr_backend
    if chosen == "funasr":
        return FunAsrAdapter(hotwords=settings.asr_hotwords)
    if chosen == "faster_whisper":
        return FasterWhisperAdapter()
    raise AsrError(f"未知的 ASR 后端：{chosen}")


def extract_asr_audio(
    source: Path, out_wav: Path, *, denoise_filter: str | None = None
) -> Path:
    """从媒体文件抽 16kHz 单声道 PCM WAV，并在 ASR 前做轻量降噪（默认 afftdn）。"""
    settings = get_settings()
    chosen_filter = settings.asr_denoise_filter if denoise_filter is None else denoise_filter
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [settings.ffmpeg_path, "-y", "-loglevel", "error", "-i", str(source), "-vn"]
    if chosen_filter:
        cmd += ["-af", chosen_filter]
    cmd += ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=settings.transcode_timeout_seconds,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AsrError(f"音频预处理失败：{exc}") from exc
    if proc.returncode != 0 or not out_wav.exists():
        out_wav.unlink(missing_ok=True)
        detail = (proc.stderr or "").strip().splitlines()
        raise AsrError(f"音频预处理失败：{detail[-1][-300:] if detail else 'ffmpeg 错误'}")
    return out_wav
