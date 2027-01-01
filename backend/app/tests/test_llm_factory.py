import json
import logging

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from app.config import get_settings
from app.core.llmfactory import (
    DEFAULT_FALLBACK,
    ImageInput,
    LLMFactory,
    LLMRequest,
    OpenAICompatibleAdapter,
    ProviderConfig,
    ProviderResponseError,
    TransientProviderError,
)
from app.db.readiness import normalize_dsn

GREETING_SCHEMA = {
    "type": "object",
    "properties": {
        "message": {"type": "string", "minLength": 1},
        "ok": {"type": "boolean"},
    },
    "required": ["message", "ok"],
}


def set_llm_env(monkeypatch, **overrides) -> None:
    defaults = {
        "AI_VIDEOS_QWEN_API_KEY": "sk-test-qwen-key",
        "AI_VIDEOS_DOUBAO_API_KEY": "sk-test-doubao-key",
        "AI_VIDEOS_LLM_RETRY_BASE_DELAY_SECONDS": "0.01",
        "AI_VIDEOS_LLM_TIMEOUT_SECONDS": "30",
    }
    defaults.update(overrides)
    for key, value in defaults.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


def ok_response(content: str, *, model: str = "qwen3-vl-plus", prompt_tokens: int = 10, completion_tokens: int = 5):
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        },
    )


def provider_of(request: httpx.Request) -> str:
    return "qwen" if "dashscope" in request.url.host else "doubao"


def make_factory(handler, *, sleeps: list[float] | None = None, jitter: float = 0.5) -> LLMFactory:
    adapter = OpenAICompatibleAdapter(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    bucket = sleeps if sleeps is not None else []
    return LLMFactory(adapter, sleeper=bucket.append, jitter=lambda: jitter)


def greeting_request(**overrides) -> LLMRequest:
    kwargs = {
        "capability": "test",
        "prompt_version": "test.v1",
        "system_prompt": "你是测试助手。",
        "user_prompt": "请返回问候 JSON。",
        "output_schema": GREETING_SCHEMA,
    }
    kwargs.update(overrides)
    return LLMRequest(**kwargs)


def call_log_rows() -> list[dict]:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        return conn.execute("SELECT * FROM llm_call_logs ORDER BY attempt, id").fetchall()


# ── 适配器契约（OpenAI 兼容协议解析与错误分类） ──


def test_adapter_parses_openai_compatible_response_and_sends_expected_request(monkeypatch):
    requests_seen: list[tuple[httpx.Request, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests_seen.append((request, body))
        return ok_response('{"message":"你好","ok":true}', prompt_tokens=7, completion_tokens=3)

    adapter = OpenAICompatibleAdapter(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    provider = ProviderConfig(
        name="qwen",
        display_name="通义千问 VL",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="sk-test-qwen-key",
        model="qwen3-vl-plus",
    )
    chat = adapter.chat_completion(
        provider=provider,
        messages=[{"role": "user", "content": "hi"}],
        response_format={"type": "json_object"},
        timeout_seconds=12.5,
    )
    assert chat.content == '{"message":"你好","ok":true}'
    assert (chat.prompt_tokens, chat.completion_tokens, chat.total_tokens) == (7, 3, 10)
    assert chat.model == "qwen3-vl-plus"

    request, body = requests_seen[0]
    assert str(request.url) == "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer sk-test-qwen-key"
    assert body["model"] == "qwen3-vl-plus"
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    assert body["response_format"] == {"type": "json_object"}


class TestAdapterErrorClassification:
    provider = ProviderConfig(
        name="qwen",
        display_name="通义千问 VL",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="k",
        model="m",
    )

    def _chat(self, handler):
        adapter = OpenAICompatibleAdapter(
            http_client=httpx.Client(transport=httpx.MockTransport(handler))
        )
        return adapter.chat_completion(
            provider=self.provider,
            messages=[{"role": "user", "content": "hi"}],
            response_format=None,
            timeout_seconds=5,
        )

    @pytest.mark.parametrize(
        ("status", "error_type"),
        [(429, "rate_limit"), (500, "server_error"), (503, "server_error")],
    )
    def test_retryable_http_statuses_are_transient(self, status, error_type):
        with pytest.raises(TransientProviderError) as excinfo:
            self._chat(lambda request: httpx.Response(status, text="busy"))
        assert excinfo.value.error_type == error_type

    def test_non_retryable_4xx_is_not_transient(self):
        with pytest.raises(ProviderResponseError) as excinfo:
            self._chat(lambda request: httpx.Response(401, text="invalid key"))
        assert excinfo.value.error_type == "http_4xx"
        assert not isinstance(excinfo.value, TransientProviderError)

    def test_timeout_and_connect_errors_are_transient(self):
        def raise_timeout(request):
            raise httpx.ReadTimeout("slow", request=request)

        with pytest.raises(TransientProviderError) as timeout_exc:
            self._chat(raise_timeout)
        assert timeout_exc.value.error_type == "timeout"

        def raise_connect(request):
            raise httpx.ConnectError("refused", request=request)

        with pytest.raises(TransientProviderError) as connect_exc:
            self._chat(raise_connect)
        assert connect_exc.value.error_type == "connection"

    def test_malformed_response_is_provider_error(self):
        with pytest.raises(ProviderResponseError) as excinfo:
            self._chat(lambda request: httpx.Response(200, json={"unexpected": True}))
        assert excinfo.value.error_type == "invalid_response"


# ── 工厂：重试 / 校验修复 / 切备 / 兜底 ──


def test_primary_success_records_call_and_returns_parsed_data(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return ok_response('{"message":"你好","ok":true}', prompt_tokens=12, completion_tokens=8)

    result = make_factory(handler).invoke(greeting_request())

    assert result.success is True
    assert result.degraded is False
    assert result.role == "primary"
    assert result.provider == "qwen"
    assert result.data == {"message": "你好", "ok": True}
    assert result.raw_content == '{"message":"你好","ok":true}'
    assert len(result.chain) == 1

    body = seen[0]
    assert body["model"] == "qwen3-vl-plus"
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][0] == {"role": "system", "content": "你是测试助手。"}
    user_text = body["messages"][1]["content"]
    assert "请返回问候 JSON。" in user_text
    assert "JSON Schema" in user_text and '"message"' in user_text and '"ok"' in user_text

    rows = call_log_rows()
    assert len(rows) == 1
    row = rows[0]
    assert row["capability"] == "test"
    assert row["prompt_version"] == "test.v1"
    assert row["provider"] == "qwen"
    assert row["model"] == "qwen3-vl-plus"
    assert row["role"] == "primary"
    assert row["attempt"] == 1
    assert row["attempt_kind"] == "initial"
    assert row["success"] is True
    assert row["error_type"] is None
    assert (row["prompt_tokens"], row["completion_tokens"], row["total_tokens"]) == (12, 8, 20)
    assert row["latency_ms"] is not None
    assert row["timeout_ms"] == 30000
    assert row["request_payload"]["prompt_summary"] == "请返回问候 JSON。"
    assert row["request_payload"]["has_output_schema"] is True
    assert row["response_payload"] == {"content": '{"message":"你好","ok":true}'}


def test_transport_retries_with_exponential_backoff_then_success(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    sleeps: list[float] = []
    responses = iter([httpx.Response(500, text="boom"), httpx.Response(429, text="slow down"), ok_response('{"message":"重试成功","ok":true}')])

    def handler(request: httpx.Request) -> httpx.Response:
        return next(responses)

    result = make_factory(handler, sleeps=sleeps, jitter=0.5).invoke(greeting_request())

    assert result.success is True and result.role == "primary"
    # base=0.01：第 1 次 0.01 + 0.005，第 2 次 0.02 + 0.005（指数退避 + jitter）
    assert sleeps == pytest.approx([0.015, 0.025])

    rows = call_log_rows()
    assert [r["attempt_kind"] for r in rows] == ["initial", "transport_retry", "transport_retry"]
    assert [r["role"] for r in rows] == ["primary", "primary", "primary"]
    assert [r["success"] for r in rows] == [False, False, True]
    assert [r["error_type"] for r in rows] == ["server_error", "rate_limit", None]
    assert [r["attempt"] for r in rows] == [1, 2, 3]


def test_validation_error_triggers_one_repair_and_succeeds(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    seen_messages: list[list[dict]] = []
    responses = iter(
        [
            ok_response("这不是 JSON"),
            ok_response('{"message":"修复成功","ok":true}', prompt_tokens=11, completion_tokens=6),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_messages.append(body["messages"])
        return next(responses)

    result = make_factory(handler).invoke(greeting_request())

    assert result.success is True and result.role == "primary"
    assert result.data == {"message": "修复成功", "ok": True}
    assert len(seen_messages) == 2
    repair_messages = seen_messages[1]
    assert len(repair_messages) == 4
    assert repair_messages[2] == {"role": "assistant", "content": "这不是 JSON"}
    assert "上一次输出未通过校验" in repair_messages[3]["content"]
    assert "非法 JSON" in repair_messages[3]["content"]

    rows = call_log_rows()
    assert [r["attempt_kind"] for r in rows] == ["initial", "validation_repair"]
    assert [r["success"] for r in rows] == [False, True]
    assert rows[0]["error_type"] == "validation"
    assert "非法 JSON" in rows[0]["error_message"]
    assert rows[1]["prompt_tokens"] == 11


def test_schema_mismatch_exhausts_repair_then_backup_succeeds(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        provider = provider_of(request)
        calls.append(provider)
        if provider == "qwen":
            # 第 1 次 schema 不符；修复后仍非法
            content = '{"message": 123, "ok": "yes"}' if calls.count("qwen") == 1 else "still not json"
            return ok_response(content)
        assert provider == "doubao"
        return ok_response('{"message":"来自备份","ok":true}', model="doubao-seed-2-2-turbo-261215")

    result = make_factory(handler).invoke(greeting_request())

    assert calls == ["qwen", "qwen", "doubao"]
    assert result.success is True
    assert result.role == "backup"
    assert result.provider == "doubao"
    assert result.data == {"message": "来自备份", "ok": True}

    rows = call_log_rows()
    assert [r["role"] for r in rows] == ["primary", "primary", "backup"]
    assert [r["attempt_kind"] for r in rows] == ["initial", "validation_repair", "backup"]
    assert [r["success"] for r in rows] == [False, False, True]
    assert [r["error_type"] for r in rows] == ["validation", "validation", None]
    assert rows[0]["provider"] == "qwen" and rows[2]["provider"] == "doubao"


def test_transport_exhausted_then_backup_executes_once_and_succeeds(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        provider = provider_of(request)
        calls.append(provider)
        if provider == "qwen":
            return httpx.Response(503, text="unavailable")
        return ok_response('{"message":"备份成功","ok":true}', model="doubao-seed-2-2-turbo-261215")

    result = make_factory(handler).invoke(greeting_request())

    assert calls == ["qwen", "qwen", "qwen", "doubao"]
    assert result.success is True and result.role == "backup" and result.provider == "doubao"
    rows = call_log_rows()
    assert [r["role"] for r in rows] == ["primary", "primary", "primary", "backup"]
    assert [r["attempt_kind"] for r in rows] == ["initial", "transport_retry", "transport_retry", "backup"]
    assert [r["success"] for r in rows] == [False, False, False, True]
    assert [r["attempt"] for r in rows] == [1, 2, 3, 4]


def test_backup_is_executed_only_once_without_retry(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        provider = provider_of(request)
        calls.append(provider)
        return httpx.Response(500, text="down")

    result = make_factory(handler).invoke(greeting_request())

    # 主力：初始 + 2 次传输重试；备份：仅 1 次
    assert calls.count("qwen") == 3
    assert calls.count("doubao") == 1
    assert result.success is False


def test_all_models_fail_returns_default_fixed_fallback(app_env, monkeypatch):
    set_llm_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="down")

    result = make_factory(handler).invoke(greeting_request())

    assert result.success is False
    assert result.degraded is True
    assert result.role == "fallback"
    assert result.provider == "fallback" and result.model == "fallback"
    assert result.data == DEFAULT_FALLBACK
    assert result.data == {"fallback": True, "message": "模型调用失败，已返回固定兜底内容"}
    assert result.raw_content is None

    rows = call_log_rows()
    assert len(rows) == 5
    assert [r["attempt_kind"] for r in rows] == [
        "initial", "transport_retry", "transport_retry", "backup", "fallback",
    ]
    fallback_row = rows[-1]
    assert fallback_row["role"] == "fallback"
    assert fallback_row["provider"] == "fallback"
    assert fallback_row["model"] == "fallback"
    assert fallback_row["success"] is True
    assert fallback_row["attempt"] == 5
    assert fallback_row["response_payload"] == {"fallback": DEFAULT_FALLBACK}


def test_capability_specific_fallback_value_is_returned(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    custom_fallback = {"highlights": [], "degraded": True}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="down")

    result = make_factory(handler).invoke(greeting_request(fallback=custom_fallback))

    assert result.degraded is True
    assert result.data == custom_fallback
    assert result.data is not custom_fallback  # 返回副本，避免调用方修改兜底常量


def test_non_transient_4xx_skips_transport_retry_and_switches_to_backup(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    sleeps: list[float] = []
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        provider = provider_of(request)
        calls.append(provider)
        if provider == "qwen":
            return httpx.Response(401, text="invalid api key")
        return ok_response('{"message":"备份接管","ok":true}', model="doubao-seed-2-2-turbo-261215")

    result = make_factory(handler, sleeps=sleeps).invoke(greeting_request())

    assert sleeps == []
    assert calls == ["qwen", "doubao"]
    assert result.role == "backup" and result.success is True
    rows = call_log_rows()
    assert [r["attempt_kind"] for r in rows] == ["initial", "backup"]
    assert rows[0]["error_type"] == "http_4xx"
    assert rows[0]["success"] is False
    assert rows[1]["success"] is True


def test_images_are_sent_to_model_but_call_log_stores_only_refs_and_hash(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    jpeg_bytes = b"\xff\xd8\xff\xe0fake-jpeg-content"
    image = ImageInput(ref="keyframes/shot000_00.jpg", sha256="abc123hash", jpeg_bytes=jpeg_bytes)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return ok_response('{"message":"看到了","ok":true}')

    result = make_factory(handler).invoke(greeting_request(images=[image]))
    assert result.success is True

    user_content = seen[0]["messages"][1]["content"]
    assert isinstance(user_content, list)
    assert user_content[0]["type"] == "text"
    assert user_content[1]["type"] == "image_url"
    assert user_content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")

    payload = call_log_rows()[0]["request_payload"]
    assert payload["image_refs"] == [{"ref": "keyframes/shot000_00.jpg", "sha256": "abc123hash"}]
    dumped = json.dumps(payload, ensure_ascii=False)
    assert "base64" not in dumped and "data:image" not in dumped
    assert "fake-jpeg-content" not in dumped


def test_unstructured_request_returns_text_without_response_format(app_env, monkeypatch):
    set_llm_env(monkeypatch)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return ok_response("纯文本回答")

    request = greeting_request(capability="test.raw", output_schema=None)
    result = make_factory(handler).invoke(request)

    assert result.success is True
    assert result.data == "纯文本回答"
    assert "response_format" not in seen[0]
    assert "JSON Schema" not in seen[0]["messages"][1]["content"]


def test_namespaced_agent_capability_and_prompt_version_are_recorded(app_env, monkeypatch):
    set_llm_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return ok_response('{"message":"高光","ok":true}')

    result = make_factory(handler).invoke(
        greeting_request(capability="analysis.highlight", prompt_version="highlight.v1")
    )
    assert result.success is True
    row = call_log_rows()[0]
    assert row["capability"] == "analysis.highlight"
    assert row["prompt_version"] == "highlight.v1"


def test_unified_log_contains_call_chain_and_never_leaks_api_key(app_env, monkeypatch, caplog):
    set_llm_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return ok_response('{"message":"日志","ok":true}')

    caplog.set_level(logging.INFO, logger="app.core.llmfactory.factory")
    make_factory(handler).invoke(greeting_request(capability="analysis.classify"))

    chain_records = [r for r in caplog.records if r.getMessage() == "llm call attempt"]
    assert len(chain_records) == 1
    record = chain_records[0]
    assert record.event == "llm_call"
    assert record.capability == "analysis.classify"
    assert record.prompt_version == "test.v1"
    assert record.provider == "qwen"
    assert record.role == "primary"
    assert record.attempt_kind == "initial"
    assert record.success is True
    assert record.prompt_tokens == 10
    assert "sk-test-qwen-key" not in caplog.text
