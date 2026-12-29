import contextvars
import json
import logging
import re
import sys
from datetime import datetime, timezone

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

_STANDARD_RECORD_ATTRS = {
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
    "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
    "created", "msecs", "relativeCreated", "thread", "threadName",
    "processName", "process", "message", "asctime", "taskName",
}

# 密钥脱敏规则（精确匹配，避免误伤 prompt_tokens / dedupe_key / hotword 等观测字段）：
# - 精确字段名
# - 指定后缀（如 *_api_key、*_secret、*_password、*_access_token）
_SENSITIVE_EXACT_KEYS = {
    "api_key", "apikey", "authorization", "password", "secret", "cookie",
    "set_cookie", "token", "access_token", "refresh_token", "id_token",
}
_SENSITIVE_SUFFIXES = ("_api_key", "_secret", "_password", "_access_token", "_refresh_token")
# 文本级兜底：常见的 sk- 样式密钥（豆包 UUID 形态的 key 依赖字段名规则脱敏）
_SECRET_TEXT_PATTERN = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")
_MASK = "***"


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    if normalized in _SENSITIVE_EXACT_KEYS:
        return True
    return normalized.endswith(_SENSITIVE_SUFFIXES)


def redact(value: object, key: str | None = None) -> object:
    """递归脱敏：敏感字段整项替换，字符串中的密钥样式片段替换。"""
    if key is not None and _is_sensitive_key(key):
        return _MASK
    if isinstance(value, dict):
        return {k: redact(v, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _SECRET_TEXT_PATTERN.sub("sk-***", value)
    return value


class JsonFormatter(logging.Formatter):
    """结构化 JSON 日志：带 request_id，自动带上 extra 字段并做密钥脱敏。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            "request_id": request_id_var.get(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_RECORD_ATTRS and not key.startswith("_"):
                payload[key] = redact(value, key)
        if record.exc_info:
            payload["exc_info"] = redact(self.formatException(record.exc_info))
        if record.stack_info:
            payload["stack_info"] = redact(self.formatStack(record.stack_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO") -> None:
    # Windows 控制台默认 GBK：尽量切到 UTF-8，避免中文路径 / 日志编码报错
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
