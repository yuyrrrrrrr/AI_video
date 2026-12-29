import json
import logging
import sys

from app.core.logging import JsonFormatter, redact


def test_redact_masks_sensitive_keys_and_secret_text():
    data = {
        "api_key": "sk-1234567890abcdef",
        "authorization": "Bearer abc",
        "access_token": "abc",
        "nested": {"password": "p@ss", "model": "qwen3-vl-plus"},
        "note": "调用失败：sk-abcdef1234567890 已拒绝",
    }

    result = redact(data)

    assert result["api_key"] == "***"
    assert result["authorization"] == "***"
    assert result["access_token"] == "***"
    assert result["nested"]["password"] == "***"
    assert result["nested"]["model"] == "qwen3-vl-plus"
    assert "sk-abcdef1234567890" not in result["note"]
    assert "sk-***" in result["note"]


def test_redact_keeps_observability_fields():
    data = {
        "prompt_tokens": 120,
        "completion_tokens": 30,
        "total_tokens": 150,
        "dedupe_key": "clip-1-analyze",
        "keywords": ["中医", "养生"],
        "hotword": "艾灸",
    }

    assert redact(data) == data


def test_json_formatter_redacts_extra_fields():
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="model call",
        args=(),
        exc_info=None,
    )
    record.api_key = "sk-1234567890abcdef"
    record.extra_payload = {"token": "secret-token", "prompt_tokens": 42}

    payload = json.loads(formatter.format(record))

    assert payload["api_key"] == "***"
    assert payload["extra_payload"]["token"] == "***"
    assert payload["extra_payload"]["prompt_tokens"] == 42


def test_json_formatter_redacts_exception_text():
    formatter = JsonFormatter()
    try:
        raise RuntimeError("boom sk-abcdef1234567890")
    except RuntimeError:
        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="unhandled",
            args=(),
            exc_info=sys.exc_info(),
        )

    rendered = formatter.format(record)

    assert "sk-abcdef1234567890" not in rendered
    assert "sk-***" in rendered
    assert "boom" in rendered
