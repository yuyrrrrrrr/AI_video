import json

import httpx
import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.core.llmfactory import DEFAULT_FALLBACK, LLMFactory, OpenAICompatibleAdapter
from app.db.readiness import normalize_dsn
from app.tests.test_llm_factory import ok_response, provider_of, set_llm_env


def make_test_factory(handler) -> LLMFactory:
    adapter = OpenAICompatibleAdapter(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return LLMFactory(adapter, sleeper=lambda _delay: None, jitter=lambda: 0.0)


def patch_factory(monkeypatch, handler) -> None:
    import app.api.llm as llm_api

    monkeypatch.setattr(llm_api, "get_llm_factory", lambda: make_test_factory(handler))


def call_log_rows() -> list[dict]:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        return conn.execute("SELECT * FROM llm_call_logs ORDER BY attempt, id").fetchall()


def test_providers_lists_config_status_without_exposing_api_keys(client, monkeypatch):
    set_llm_env(monkeypatch, AI_VIDEOS_QWEN_API_KEY="sk-secret-qwen-key", AI_VIDEOS_DOUBAO_API_KEY="")

    response = client.get("/api/v1/llm/providers")
    assert response.status_code == 200
    providers = {item["name"]: item for item in response.json()}
    assert set(providers) == {"qwen", "doubao"}
    assert providers["qwen"]["configured"] is True
    assert providers["doubao"]["configured"] is False
    assert providers["qwen"]["model"] == "qwen3-vl-plus"
    assert providers["doubao"]["model"] == "doubao-seed-2-2-turbo-261215"
    assert "api_key" not in providers["qwen"]
    assert "sk-secret-qwen-key" not in response.text


def test_routing_get_put_persists_validates_and_applies_immediately(client, monkeypatch):
    set_llm_env(monkeypatch)

    initial = client.get("/api/v1/llm/routing")
    assert initial.status_code == 200
    assert initial.json()["primary_provider"] == "qwen"
    assert initial.json()["backup_provider"] == "doubao"

    switched = client.put(
        "/api/v1/llm/routing", json={"primary_provider": "doubao", "backup_provider": "qwen"}
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["primary_provider"] == "doubao"
    assert switched.json()["backup_provider"] == "qwen"
    assert client.get("/api/v1/llm/routing").json()["primary_provider"] == "doubao"

    # 非法路由：未知供应商 / 主备相同，均返回明确业务错误且不改变已持久化的路由
    unknown = client.put(
        "/api/v1/llm/routing", json={"primary_provider": "gpt", "backup_provider": "qwen"}
    )
    assert unknown.status_code == 400
    assert unknown.json()["error"]["code"] == "invalid_llm_provider"
    assert "gpt" in unknown.json()["error"]["message"]

    same = client.put(
        "/api/v1/llm/routing", json={"primary_provider": "qwen", "backup_provider": "qwen"}
    )
    assert same.status_code == 400
    assert same.json()["error"]["code"] == "invalid_llm_routing"
    assert "不能相同" in same.json()["error"]["message"]
    assert client.get("/api/v1/llm/routing").json()["primary_provider"] == "doubao"

    # 热生效：立即用新路由发起测试生成，主力变成 doubao（无需重启）
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(provider_of(request))
        return ok_response(
            '{"message":"切换后","ok":true}', model="doubao-seed-2-2-turbo-261215"
        )

    patch_factory(monkeypatch, handler)
    result = client.post("/api/v1/llm/test", json={})
    assert result.status_code == 200, result.text
    assert calls == ["doubao"]
    assert result.json()["provider"] == "doubao"
    assert result.json()["role"] == "primary"

    # 持久化：重建应用后路由仍是切换后的值
    get_settings.cache_clear()
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as recreated:
        routing = recreated.get("/api/v1/llm/routing").json()
        assert routing["primary_provider"] == "doubao"
        assert routing["backup_provider"] == "qwen"


def test_llm_test_endpoint_returns_result_elapsed_and_degradation_chain(client, monkeypatch):
    set_llm_env(monkeypatch)
    prompts_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompts_seen.append(body["messages"][1]["content"])
        if provider_of(request) == "qwen":
            return httpx.Response(401, text="bad key")
        return ok_response('{"message":"来自豆包","ok":true}', model="doubao-seed-2-2-turbo-261215")

    patch_factory(monkeypatch, handler)
    response = client.post(
        "/api/v1/llm/test",
        json={"prompt": "请做一个自定义连通性测试"},
        headers={"X-Request-ID": "req-llm-chain-1"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["X-Request-ID"] == "req-llm-chain-1"
    body = response.json()

    assert body["success"] is True
    assert body["degraded"] is False
    assert body["role"] == "backup"
    assert body["provider"] == "doubao"
    assert body["result"] == {"message": "来自豆包", "ok": True}
    assert body["capability"] == "test"
    assert body["prompt_version"] == "test.v1"
    assert body["elapsed_ms"] >= 0
    assert "请做一个自定义连通性测试" in prompts_seen[0]
    chain = body["chain"]
    assert [(c["role"], c["attempt_kind"], c["provider"], c["success"]) for c in chain] == [
        ("primary", "initial", "qwen", False),
        ("backup", "backup", "doubao", True),
    ]
    assert chain[0]["error_type"] == "http_4xx"
    assert all(c["latency_ms"] is not None for c in chain)

    rows = call_log_rows()
    assert len(rows) == 2
    assert all(r["capability"] == "test" and r["prompt_version"] == "test.v1" for r in rows)
    assert all(r["request_id"] == "req-llm-chain-1" for r in rows)
    assert rows[0]["request_payload"]["prompt_summary"].startswith("请做一个自定义连通性测试")


def test_llm_test_endpoint_all_providers_fail_returns_fixed_fallback(client, monkeypatch):
    set_llm_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="down")

    patch_factory(monkeypatch, handler)
    response = client.post("/api/v1/llm/test", json={})
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["success"] is False
    assert body["degraded"] is True
    assert body["role"] == "fallback"
    assert body["provider"] == "fallback"
    assert body["result"] == DEFAULT_FALLBACK
    kinds = [c["attempt_kind"] for c in body["chain"]]
    assert kinds == ["initial", "transport_retry", "transport_retry", "backup", "fallback"]
    assert len(call_log_rows()) == 5
