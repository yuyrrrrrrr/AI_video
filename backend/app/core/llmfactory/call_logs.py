"""llm_call_logs 调用记录写入（数据飞轮原料）：每次尝试一行。"""

from typing import Any

from psycopg.types.json import Jsonb

from app.core.logging import request_id_var
from app.db.connection import open_connection


def record_llm_call(
    *,
    capability: str,
    prompt_version: str,
    provider: str,
    model: str,
    role: str,
    attempt: int,
    attempt_kind: str,
    success: bool,
    project_id: str | None = None,
    error_type: str | None = None,
    error_message: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
    latency_ms: int | None = None,
    timeout_ms: int | None = None,
    request_payload: dict[str, Any] | None = None,
    response_payload: dict[str, Any] | None = None,
) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO llm_call_logs (
                request_id, project_id, capability, prompt_version, provider, model,
                role, attempt, attempt_kind, success, error_type, error_message,
                prompt_tokens, completion_tokens, total_tokens, latency_ms, timeout_ms,
                request_payload, response_payload
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                request_id_var.get(),
                project_id,
                capability,
                prompt_version or "v1",
                provider,
                model,
                role,
                attempt,
                attempt_kind,
                success,
                error_type,
                error_message[:500] if error_message else None,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                latency_ms,
                timeout_ms,
                Jsonb(request_payload) if request_payload is not None else None,
                Jsonb(response_payload) if response_payload is not None else None,
            ),
        )
