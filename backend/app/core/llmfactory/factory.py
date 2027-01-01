"""大模型工厂：统一调用端口 + 两层失败语义 + 三层兜底 + 调用记录（ticket 05）。

- 传输层错误（超时 / 连接 / 429 / 5xx）：指数退避 + jitter 重试最多 max_retries 次（默认 2）；
- 校验层错误（非法 JSON / JSON Schema 不符）：回喂校验错误修复 1 次（不占传输重试次数）；
- 主力仍失败 → 切换备份模型执行 1 次（attempt_kind = backup）→ 仍失败返回该能力的兜底固定内容；
- 每次尝试（含失败、重试、修复、切备、兜底）各写一行 llm_call_logs，并输出统一调用链日志。
"""

import base64
import copy
import hashlib
import json
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import jsonschema

from app.config import get_settings
from app.core.llmfactory.adapter import (
    LLMProviderError,
    OpenAICompatibleAdapter,
    TransientProviderError,
)
from app.core.llmfactory.call_logs import record_llm_call
from app.core.llmfactory.providers import (
    ProviderConfig,
    get_provider_registry,
    get_routing,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

# 通用兜底固定内容：能力未提供专属兜底值时返回
DEFAULT_FALLBACK: dict[str, Any] = {
    "fallback": True,
    "message": "模型调用失败，已返回固定兜底内容",
}

_REPAIR_INSTRUCTION = (
    "上一次输出未通过校验：\n- {errors}\n"
    "请修正后只返回一个合法的 JSON 对象，不要包含任何其他内容。"
)


@dataclass(frozen=True)
class ImageInput:
    """模型输入的关键帧：ref / sha256 进调用记录，jpeg_bytes 只用于出站请求。"""

    ref: str
    sha256: str
    jpeg_bytes: bytes


@dataclass
class LLMRequest:
    capability: str  # 命名空间能力名：<agent>.<node> 或 test
    prompt_version: str
    system_prompt: str
    user_prompt: str
    output_schema: dict[str, Any] | None = None
    images: list[ImageInput] = field(default_factory=list)
    project_id: str | None = None
    timeout_seconds: float | None = None
    max_retries: int | None = None
    fallback: Any = None  # 能力专属兜底固定内容；None 时用 DEFAULT_FALLBACK


@dataclass(frozen=True)
class AttemptTrace:
    attempt: int
    role: str
    attempt_kind: str
    provider: str
    model: str
    success: bool
    error_type: str | None
    error_message: str | None
    latency_ms: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None


@dataclass
class LLMResult:
    data: Any
    success: bool
    degraded: bool
    role: str  # primary / backup / fallback
    provider: str
    model: str
    raw_content: str | None
    elapsed_ms: int
    chain: list[AttemptTrace]
    capability: str
    prompt_version: str


def validate_json_output(content: str, schema: dict[str, Any]) -> tuple[Any, list[str]]:
    """解析模型输出并做 JSON Schema 校验；返回 (解析结果, 错误列表)。"""
    text = (content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        return None, [f"非法 JSON：{exc}"]
    if not isinstance(data, dict):
        return None, ["顶层必须是 JSON 对象"]
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda err: list(err.absolute_path))
    if errors:
        return None, [
            f"{'/'.join(str(part) for part in err.absolute_path) or '$'}: {err.message}"
            for err in errors[:5]
        ]
    return data, []


def _build_messages(request: LLMRequest) -> list[dict[str, Any]]:
    """组装 messages：提示词内嵌 JSON Schema；关键帧以 data URL 附在 user 消息中。"""
    user_text = request.user_prompt
    if request.output_schema is not None:
        user_text = (
            f"{request.user_prompt}\n\n"
            "【输出格式】只输出一个符合以下 JSON Schema 的 JSON 对象，不要输出任何其他说明文字：\n"
            f"{json.dumps(request.output_schema, ensure_ascii=False)}"
        )
    content: Any
    if request.images:
        content = [{"type": "text", "text": user_text}]
        for image in request.images:
            encoded = base64.b64encode(image.jpeg_bytes).decode("ascii")
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}
            )
    else:
        content = user_text
    return [
        {"role": "system", "content": request.system_prompt},
        {"role": "user", "content": content},
    ]


def _build_request_payload(request: LLMRequest) -> dict[str, Any]:
    """调用记录里的请求摘要：提示摘要 + 关键帧引用 / 哈希，绝不存 base64 原图。"""
    return {
        "prompt_version": request.prompt_version,
        "system_prompt_sha256": hashlib.sha256(request.system_prompt.encode("utf-8")).hexdigest(),
        "user_prompt_sha256": hashlib.sha256(request.user_prompt.encode("utf-8")).hexdigest(),
        "prompt_summary": request.user_prompt[:500],
        "image_refs": [{"ref": image.ref, "sha256": image.sha256} for image in request.images],
        "has_output_schema": request.output_schema is not None,
    }


def _ms(started: float) -> int:
    return max(0, int(round((time.perf_counter() - started) * 1000)))


def _timeout_ms(timeout_seconds: float) -> int:
    return int(round(timeout_seconds * 1000))


class LLMFactory:
    def __init__(
        self,
        adapter: OpenAICompatibleAdapter | None = None,
        *,
        sleeper: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._adapter = adapter or OpenAICompatibleAdapter()
        self._sleep = sleeper
        self._jitter = jitter

    def invoke(self, request: LLMRequest) -> LLMResult:
        started = time.perf_counter()
        settings = get_settings()
        routing = get_routing()
        registry = get_provider_registry()
        primary = registry.get(routing.primary_provider)
        backup = registry.get(routing.backup_provider)
        if primary is None or backup is None:
            raise RuntimeError(f"模型路由配置无效：{routing.primary_provider} → {routing.backup_provider}")

        timeout = settings.llm_timeout_seconds if request.timeout_seconds is None else request.timeout_seconds
        max_retries = settings.llm_max_retries if request.max_retries is None else request.max_retries
        base_delay = settings.llm_retry_base_delay_seconds
        request_payload = _build_request_payload(request)
        response_format = {"type": "json_object"} if request.output_schema is not None else None

        chain: list[AttemptTrace] = []
        attempt_counter = {"n": 0}

        def log_attempt(
            *,
            provider_name: str,
            model: str,
            role: str,
            attempt_kind: str,
            success: bool,
            error_type: str | None = None,
            error_message: str | None = None,
            latency_ms: int | None = None,
            prompt_tokens: int | None = None,
            completion_tokens: int | None = None,
            total_tokens: int | None = None,
            response_payload: dict[str, Any] | None = None,
        ) -> None:
            attempt_counter["n"] += 1
            attempt_no = attempt_counter["n"]
            record_llm_call(
                capability=request.capability,
                prompt_version=request.prompt_version,
                provider=provider_name,
                model=model,
                role=role,
                attempt=attempt_no,
                attempt_kind=attempt_kind,
                success=success,
                project_id=request.project_id,
                error_type=error_type,
                error_message=error_message,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                latency_ms=latency_ms,
                timeout_ms=_timeout_ms(timeout),
                request_payload=request_payload,
                response_payload=response_payload,
            )
            chain.append(
                AttemptTrace(
                    attempt=attempt_no,
                    role=role,
                    attempt_kind=attempt_kind,
                    provider=provider_name,
                    model=model,
                    success=success,
                    error_type=error_type,
                    error_message=error_message,
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                )
            )
            logger.info(
                "llm call attempt",
                extra={
                    "event": "llm_call",
                    "capability": request.capability,
                    "prompt_version": request.prompt_version,
                    "provider": provider_name,
                    "model": model,
                    "role": role,
                    "attempt": attempt_no,
                    "attempt_kind": attempt_kind,
                    "success": success,
                    "error_type": error_type,
                    "latency_ms": latency_ms,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                },
            )

        def succeed(provider: ProviderConfig, model: str, role: str, data: Any, content: str) -> LLMResult:
            return LLMResult(
                data=data,
                success=True,
                degraded=False,
                role=role,
                provider=provider.name,
                model=model,
                raw_content=content,
                elapsed_ms=_ms(started),
                chain=chain,
                capability=request.capability,
                prompt_version=request.prompt_version,
            )

        def fallback(primary_name: str, backup_name: str) -> LLMResult:
            fallback_value = (
                copy.deepcopy(request.fallback) if request.fallback is not None else copy.deepcopy(DEFAULT_FALLBACK)
            )
            log_attempt(
                provider_name="fallback",
                model="fallback",
                role="fallback",
                attempt_kind="fallback",
                success=True,
                response_payload={"fallback": fallback_value},
            )
            logger.warning(
                "llm call fell back",
                extra={
                    "event": "llm_call_fallback",
                    "capability": request.capability,
                    "prompt_version": request.prompt_version,
                    "primary_provider": primary_name,
                    "backup_provider": backup_name,
                },
            )
            return LLMResult(
                data=fallback_value,
                success=False,
                degraded=True,
                role="fallback",
                provider="fallback",
                model="fallback",
                raw_content=None,
                elapsed_ms=_ms(started),
                chain=chain,
                capability=request.capability,
                prompt_version=request.prompt_version,
            )

        # ── 主力：传输重试 + 校验修复 1 次 ──
        messages = _build_messages(request)
        transport_retries = 0
        repairs = 0
        next_kind = "initial"
        while True:
            attempt_started = time.perf_counter()
            try:
                chat = self._adapter.chat_completion(
                    provider=primary,
                    messages=messages,
                    response_format=response_format,
                    timeout_seconds=timeout,
                )
            except LLMProviderError as exc:
                log_attempt(
                    provider_name=primary.name,
                    model=primary.model,
                    role="primary",
                    attempt_kind=next_kind,
                    success=False,
                    error_type=exc.error_type,
                    error_message=str(exc),
                    latency_ms=_ms(attempt_started),
                )
                if isinstance(exc, TransientProviderError) and transport_retries < max_retries:
                    transport_retries += 1
                    delay = base_delay * (2 ** (transport_retries - 1)) + self._jitter() * base_delay
                    self._sleep(delay)
                    next_kind = "transport_retry"
                    continue
                break

            latency_ms = _ms(attempt_started)
            tokens = (chat.prompt_tokens, chat.completion_tokens, chat.total_tokens)
            if request.output_schema is None:
                log_attempt(
                    provider_name=primary.name,
                    model=chat.model,
                    role="primary",
                    attempt_kind=next_kind,
                    success=True,
                    latency_ms=latency_ms,
                    prompt_tokens=tokens[0],
                    completion_tokens=tokens[1],
                    total_tokens=tokens[2],
                    response_payload={"content": chat.content},
                )
                return succeed(primary, chat.model, "primary", chat.content, chat.content)

            data, errors = validate_json_output(chat.content, request.output_schema)
            if not errors:
                log_attempt(
                    provider_name=primary.name,
                    model=chat.model,
                    role="primary",
                    attempt_kind=next_kind,
                    success=True,
                    latency_ms=latency_ms,
                    prompt_tokens=tokens[0],
                    completion_tokens=tokens[1],
                    total_tokens=tokens[2],
                    response_payload={"content": chat.content},
                )
                return succeed(primary, chat.model, "primary", data, chat.content)

            log_attempt(
                provider_name=primary.name,
                model=chat.model,
                role="primary",
                attempt_kind=next_kind,
                success=False,
                error_type="validation",
                error_message="; ".join(errors),
                latency_ms=latency_ms,
                prompt_tokens=tokens[0],
                completion_tokens=tokens[1],
                total_tokens=tokens[2],
                response_payload={"content": chat.content},
            )
            if repairs < 1:
                repairs += 1
                messages = messages + [
                    {"role": "assistant", "content": chat.content},
                    {
                        "role": "user",
                        "content": _REPAIR_INSTRUCTION.format(errors="; ".join(errors)),
                    },
                ]
                next_kind = "validation_repair"
                continue
            break

        # ── 备份：执行 1 次 ──
        backup_messages = _build_messages(request)
        attempt_started = time.perf_counter()
        try:
            chat = self._adapter.chat_completion(
                provider=backup,
                messages=backup_messages,
                response_format=response_format,
                timeout_seconds=timeout,
            )
        except LLMProviderError as exc:
            log_attempt(
                provider_name=backup.name,
                model=backup.model,
                role="backup",
                attempt_kind="backup",
                success=False,
                error_type=exc.error_type,
                error_message=str(exc),
                latency_ms=_ms(attempt_started),
            )
            return fallback(primary.name, backup.name)

        latency_ms = _ms(attempt_started)
        tokens = (chat.prompt_tokens, chat.completion_tokens, chat.total_tokens)
        if request.output_schema is None:
            log_attempt(
                provider_name=backup.name,
                model=chat.model,
                role="backup",
                attempt_kind="backup",
                success=True,
                latency_ms=latency_ms,
                prompt_tokens=tokens[0],
                completion_tokens=tokens[1],
                total_tokens=tokens[2],
                response_payload={"content": chat.content},
            )
            return succeed(backup, chat.model, "backup", chat.content, chat.content)

        data, errors = validate_json_output(chat.content, request.output_schema)
        if not errors:
            log_attempt(
                provider_name=backup.name,
                model=chat.model,
                role="backup",
                attempt_kind="backup",
                success=True,
                latency_ms=latency_ms,
                prompt_tokens=tokens[0],
                completion_tokens=tokens[1],
                total_tokens=tokens[2],
                response_payload={"content": chat.content},
            )
            return succeed(backup, chat.model, "backup", data, chat.content)

        log_attempt(
            provider_name=backup.name,
            model=chat.model,
            role="backup",
            attempt_kind="backup",
            success=False,
            error_type="validation",
            error_message="; ".join(errors),
            latency_ms=latency_ms,
            prompt_tokens=tokens[0],
            completion_tokens=tokens[1],
            total_tokens=tokens[2],
            response_payload={"content": chat.content},
        )
        return fallback(primary.name, backup.name)


def get_llm_factory() -> LLMFactory:
    return LLMFactory()
