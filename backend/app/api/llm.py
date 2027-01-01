from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.core.llmfactory import LLMRequest, get_llm_factory
from app.core.llmfactory.providers import (
    get_routing,
    list_providers_public,
    update_routing,
)

router = APIRouter(prefix="/llm", tags=["llm"])

# 测试生成的结构化输出 schema
TEST_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "message": {"type": "string", "minLength": 1},
        "ok": {"type": "boolean"},
    },
    "required": ["message", "ok"],
}


class RoutingUpdate(BaseModel):
    primary_provider: str
    backup_provider: str


class LLMTestRequest(BaseModel):
    prompt: str | None = Field(default=None, max_length=2000)


def _routing_payload(routing) -> dict[str, Any]:
    return {
        "primary_provider": routing.primary_provider,
        "backup_provider": routing.backup_provider,
        "updated_at": routing.updated_at,
    }


@router.get("/providers")
def get_providers():
    """模型供应商列表与配置状态（不返回 API key 明文）。"""
    return list_providers_public()


@router.get("/routing")
def get_routing_endpoint():
    return _routing_payload(get_routing())


@router.put("/routing")
def put_routing(payload: RoutingUpdate):
    routing = update_routing(payload.primary_provider, payload.backup_provider)
    return _routing_payload(routing)


@router.post("/test")
def test_generation(payload: LLMTestRequest | None = None):
    """用当前路由发起一次测试生成，返回结果、耗时与实际降级链路。"""
    system_prompt = "你是一个用于验证模型连通性的助手。请始终按要求的 JSON 结构输出。"
    user_prompt = (
        "请返回一个 JSON 对象，包含 message（一句简短的中文问候）与 ok（布尔值 true），"
        "用于验证模型连通性。"
    )
    if payload and payload.prompt and payload.prompt.strip():
        user_prompt = payload.prompt.strip()

    request = LLMRequest(
        capability="test",
        prompt_version="test.v1",
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        output_schema=TEST_OUTPUT_SCHEMA,
    )
    result = get_llm_factory().invoke(request)
    return {
        "result": result.data,
        "success": result.success,
        "degraded": result.degraded,
        "role": result.role,
        "provider": result.provider,
        "model": result.model,
        "elapsed_ms": result.elapsed_ms,
        "capability": result.capability,
        "prompt_version": result.prompt_version,
        "raw_content": result.raw_content,
        "chain": [
            {
                "attempt": trace.attempt,
                "role": trace.role,
                "attempt_kind": trace.attempt_kind,
                "provider": trace.provider,
                "model": trace.model,
                "success": trace.success,
                "error_type": trace.error_type,
                "error_message": trace.error_message,
                "latency_ms": trace.latency_ms,
                "prompt_tokens": trace.prompt_tokens,
                "completion_tokens": trace.completion_tokens,
                "total_tokens": trace.total_tokens,
            }
            for trace in result.chain
        ],
    }
