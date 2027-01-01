"""OpenAI 兼容 Chat Completions 协议适配器（通义千问 / 豆包共用）与错误分类。"""

from dataclasses import dataclass
from typing import Any

import httpx

from app.core.llmfactory.providers import ProviderConfig


class LLMProviderError(Exception):
    """供应商调用失败基类；error_type 写入 llm_call_logs.error_type。"""

    error_type = "provider"

    def __init__(self, message: str, *, error_type: str | None = None) -> None:
        super().__init__(message)
        if error_type:
            self.error_type = error_type


class TransientProviderError(LLMProviderError):
    """可重试的传输层错误：超时 / 连接异常 / 429 / 5xx。"""

    error_type = "transport"


class ProviderResponseError(LLMProviderError):
    """不可重试的供应商错误：其他 4xx / 响应结构不合法。"""

    error_type = "provider"


@dataclass(frozen=True)
class ChatResult:
    content: str
    model: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    raw: dict[str, Any] | None = None


def _snippet(response: httpx.Response, limit: int = 200) -> str:
    try:
        return (response.text or "")[:limit]
    except Exception:
        return ""


class OpenAICompatibleAdapter:
    """按 OpenAI 兼容 Chat Completions 协议调用供应商。

    可注入 httpx.Client（测试用 httpx.MockTransport）；未注入时每次调用新建临时 Client。
    """

    def __init__(self, *, http_client: httpx.Client | None = None) -> None:
        self._http_client = http_client

    def chat_completion(
        self,
        *,
        provider: ProviderConfig,
        messages: list[dict[str, Any]],
        response_format: dict[str, Any] | None,
        timeout_seconds: float,
    ) -> ChatResult:
        url = provider.base_url.rstrip("/") + "/chat/completions"
        payload: dict[str, Any] = {"model": provider.model, "messages": messages}
        if response_format is not None:
            payload["response_format"] = response_format
        headers = {"Content-Type": "application/json"}
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"

        try:
            if self._http_client is not None:
                response = self._http_client.post(
                    url, json=payload, headers=headers, timeout=timeout_seconds
                )
            else:
                with httpx.Client() as client:
                    response = client.post(
                        url, json=payload, headers=headers, timeout=timeout_seconds
                    )
        except httpx.TimeoutException as exc:
            raise TransientProviderError(
                f"请求超时（{timeout_seconds} 秒）：{exc}", error_type="timeout"
            ) from exc
        except httpx.ConnectError as exc:
            raise TransientProviderError(f"连接失败：{exc}", error_type="connection") from exc
        except httpx.TransportError as exc:
            raise TransientProviderError(f"传输层错误：{exc}", error_type="connection") from exc

        status = response.status_code
        if status == 429:
            raise TransientProviderError(
                f"HTTP 429 限流：{_snippet(response)}", error_type="rate_limit"
            )
        if status >= 500:
            raise TransientProviderError(
                f"HTTP {status}：{_snippet(response)}", error_type="server_error"
            )
        if status >= 400:
            raise ProviderResponseError(
                f"HTTP {status}：{_snippet(response)}", error_type="http_4xx"
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderResponseError("供应商响应不是合法 JSON", error_type="invalid_response") from exc

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderResponseError(
                "供应商响应缺少 choices[0].message.content", error_type="invalid_response"
            ) from exc
        if not isinstance(content, str):
            raise ProviderResponseError("供应商响应 content 不是字符串", error_type="invalid_response")

        usage = data.get("usage") or {}

        def _token(key: str) -> int | None:
            value = usage.get(key)
            return int(value) if isinstance(value, (int, float)) else None

        return ChatResult(
            content=content,
            model=str(data.get("model") or provider.model),
            prompt_tokens=_token("prompt_tokens"),
            completion_tokens=_token("completion_tokens"),
            total_tokens=_token("total_tokens"),
            raw=data,
        )
