"""后台任务框架（ticket 03）：PostgreSQL jobs 表 + SKIP LOCKED 领取 + lease / 心跳 + 去重 + 优先级。"""

import threading
from typing import Any

from psycopg.types.json import Jsonb

from app.db.connection import open_connection


def enqueue_job(
    *,
    kind: str,
    payload: dict | None = None,
    project_id: str | None = None,
    priority: int = 0,
    dedupe_key: str | None = None,
) -> str:
    """入队一个 pending 任务；dedupe_key 命中 pending / running 任务时返回既有任务 ID（幂等去重）。"""
    with open_connection() as conn, conn.cursor() as cur:
        if dedupe_key is not None:
            cur.execute(
                """
                INSERT INTO jobs (project_id, kind, status, priority, dedupe_key, payload)
                VALUES (%s, %s, 'pending', %s, %s, %s)
                ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL
                    AND status IN ('pending', 'running')
                DO NOTHING
                RETURNING id
                """,
                (project_id, kind, priority, dedupe_key, Jsonb(payload or {})),
            )
            row = cur.fetchone()
            if row is not None:
                return str(row["id"])
            cur.execute(
                "SELECT id FROM jobs WHERE dedupe_key = %s AND status IN ('pending', 'running') "
                "ORDER BY created_at DESC LIMIT 1",
                (dedupe_key,),
            )
            return str(cur.fetchone()["id"])
        cur.execute(
            "INSERT INTO jobs (project_id, kind, status, priority, dedupe_key, payload) "
            "VALUES (%s, %s, 'pending', %s, NULL, %s) RETURNING id",
            (project_id, kind, priority, Jsonb(payload or {})),
        )
        return str(cur.fetchone()["id"])


def recover_expired_leases() -> int:
    """重启 / 崩溃恢复：把租约已过期的 running 任务重新置为 pending 等待重领。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE jobs
            SET status = 'pending', lease_expires_at = NULL, heartbeat_at = NULL, updated_at = now()
            WHERE status = 'running'
              AND lease_expires_at IS NOT NULL AND lease_expires_at < now()
            """
        )
        return cur.rowcount


def claim_next_job(*, kinds: list[str], lease_seconds: int) -> dict | None:
    """按 优先级高 → 创建早 领取一个 pending 任务，并设置租约与心跳；无任务返回 None。"""
    recover_expired_leases()
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id FROM jobs
            WHERE kind = ANY(%s) AND status = 'pending'
            ORDER BY priority DESC, created_at, id
            LIMIT 1
            FOR UPDATE SKIP LOCKED
            """,
            (kinds,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        cur.execute(
            """
            UPDATE jobs
            SET status = 'running',
                started_at = COALESCE(started_at, now()),
                heartbeat_at = now(),
                lease_expires_at = now() + (%s * interval '1 second'),
                attempts = attempts + 1,
                updated_at = now()
            WHERE id = %s
            RETURNING id, kind, payload, project_id, attempts, progress
            """,
            (lease_seconds, row["id"]),
        )
        return cur.fetchone()


def heartbeat_job(job_id: str, lease_seconds: int) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE jobs
            SET heartbeat_at = now(),
                lease_expires_at = now() + (%s * interval '1 second'),
                updated_at = now()
            WHERE id = %s AND status = 'running'
            """,
            (lease_seconds, job_id),
        )


def update_job_progress(job_id: str, progress: int) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET progress = GREATEST(0, LEAST(100, %s)), updated_at = now() "
            "WHERE id = %s",
            (int(progress), job_id),
        )


def finish_job(
    job_id: str,
    status: str,
    *,
    error_message: str | None = None,
    result: Any = None,
) -> None:
    """任务结束：succeeded 写进度 100 与 result；failed 写错误信息与结束时间。"""
    with open_connection() as conn, conn.cursor() as cur:
        if status == "succeeded":
            cur.execute(
                "UPDATE jobs SET status = 'succeeded', progress = 100, error_message = NULL, "
                "result = %s, finished_at = now(), updated_at = now() WHERE id = %s",
                (Jsonb(result) if result is not None else None, job_id),
            )
        else:
            cur.execute(
                "UPDATE jobs SET status = 'failed', error_message = %s, finished_at = now(), "
                "updated_at = now() WHERE id = %s",
                (error_message, job_id),
            )


def list_jobs(
    project_id, *, kind: str | None = None, status: str | None = None, limit: int = 100
) -> list[dict]:
    """按项目查询任务详情（可选 kind / status 过滤），供前端与测试查看任务状态。"""
    clauses = ["project_id = %s"]
    params: list[Any] = [str(project_id)]
    if kind:
        clauses.append("kind = %s")
        params.append(kind)
    if status:
        clauses.append("status = %s")
        params.append(status)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, project_id, kind, status, priority, progress, attempts, payload, result, "
            "error_message, created_at, started_at, finished_at, updated_at FROM jobs "
            f"WHERE {' AND '.join(clauses)} ORDER BY created_at DESC, id DESC LIMIT %s",
            (*params, limit),
        )
        rows = cur.fetchall()
    for row in rows:
        row["id"] = str(row["id"])
        if row["project_id"] is not None:
            row["project_id"] = str(row["project_id"])
    return rows


class JobHeartbeat:
    """任务执行期间按固定间隔续租（心跳线程），避免长任务被误判为过期。"""

    def __init__(self, job_id: str, lease_seconds: int) -> None:
        self._job_id = job_id
        self._lease_seconds = lease_seconds
        self._interval = max(lease_seconds / 3.0, 0.2)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                heartbeat_job(self._job_id, self._lease_seconds)
            except Exception:
                pass

    def __enter__(self) -> "JobHeartbeat":
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
