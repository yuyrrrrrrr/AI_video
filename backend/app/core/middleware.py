import time
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.exceptions import error_response
from app.core.logging import get_logger, request_id_var


class RequestContextMiddleware:
    """纯 ASGI 中间件：贯穿请求 ID、访问日志与未捕获异常兜底。

    不使用 BaseHTTPMiddleware，因为它会在内层任务组中运行下游应用，
    未捕获异常穿透时 request_id 上下文会在外层异常处理器执行前被重置。
    本中间件自己捕获未处理异常并返回统一 500 错误体（带 X-Request-ID）。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in (scope.get("headers") or [])}
        incoming = headers.get(b"x-request-id")
        request_id = incoming.decode("latin-1") if incoming else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        logger = get_logger("app.http")
        started = time.perf_counter()
        status_code = 500
        response_started = False
        method = scope.get("method", "")
        path = scope.get("path", "")

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                raw_headers = [
                    (k, v)
                    for k, v in (message.get("headers") or [])
                    if k.lower() != b"x-request-id"
                ]
                raw_headers.append((b"x-request-id", request_id.encode("latin-1")))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            logger.exception(
                "unhandled exception",
                extra={
                    "event": "http_request",
                    "request_id": request_id,
                    "method": method,
                    "path": path,
                    "status_code": 500,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            if response_started:
                raise
            response = error_response("internal_error", "服务器内部错误", 500)
            await response(scope, receive, send_with_request_id)
        else:
            logger.info(
                "request completed",
                extra={
                    "event": "http_request",
                    "request_id": request_id,
                    "method": method,
                    "path": path,
                    "status_code": status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
        finally:
            request_id_var.reset(token)
