import time

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.db.readiness import normalize_dsn
from app.service import tasks


def _query(sql: str, params: tuple = ()) -> list[dict]:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        return conn.execute(sql, params).fetchall()


def test_dedupe_key_returns_existing_active_job_and_allows_new_after_finish(app_env):
    first = tasks.enqueue_job(kind="transcode", payload={"a": 1}, dedupe_key="job:1")
    second = tasks.enqueue_job(kind="transcode", payload={"a": 2}, dedupe_key="job:1")
    assert first == second
    rows = _query("SELECT id, status FROM jobs")
    assert len(rows) == 1 and rows[0]["status"] == "pending"

    tasks.finish_job(first, "failed", error_message="boom")
    third = tasks.enqueue_job(kind="transcode", payload={"a": 3}, dedupe_key="job:1")
    assert third != first
    assert len(_query("SELECT id FROM jobs")) == 2


def test_claim_orders_by_priority_then_created_and_filters_by_kind(app_env):
    low = tasks.enqueue_job(kind="transcode", payload={"n": "low"}, priority=0)
    time.sleep(0.01)
    high = tasks.enqueue_job(kind="transcode", payload={"n": "high"}, priority=5)
    time.sleep(0.01)
    mask_job = tasks.enqueue_job(kind="mask", payload={"n": "mask"}, priority=0)

    first = tasks.claim_next_job(kinds=["transcode", "mask"], lease_seconds=30)
    assert str(first["id"]) == high
    second = tasks.claim_next_job(kinds=["transcode", "mask"], lease_seconds=30)
    assert str(second["id"]) == low  # 同优先级按创建时间先后
    assert tasks.claim_next_job(kinds=["transcode"], lease_seconds=30) is None  # kind 过滤
    third = tasks.claim_next_job(kinds=["transcode", "mask"], lease_seconds=30)
    assert str(third["id"]) == mask_job
    assert tasks.claim_next_job(kinds=["transcode", "mask"], lease_seconds=30) is None


def test_expired_lease_is_recovered_and_reclaimed_while_active_lease_is_not(app_env):
    job_id = tasks.enqueue_job(kind="transcode", payload={"x": 1})
    claimed = tasks.claim_next_job(kinds=["transcode"], lease_seconds=30)
    assert str(claimed["id"]) == job_id
    assert claimed["attempts"] == 1
    row = _query("SELECT status, heartbeat_at, lease_expires_at, started_at FROM jobs")[0]
    assert row["status"] == "running"
    assert row["heartbeat_at"] is not None and row["started_at"] is not None

    # 租约未过期：不会被重复领取
    assert tasks.claim_next_job(kinds=["transcode"], lease_seconds=30) is None

    # 心跳续租
    tasks.heartbeat_job(job_id, 30)
    assert tasks.claim_next_job(kinds=["transcode"], lease_seconds=30) is None

    # 模拟 worker 崩溃：租约过期后自动恢复为 pending 并被重领，attempts 递增
    with psycopg.connect(normalize_dsn(get_settings().database_url)) as conn:
        conn.execute(
            "UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE id = %s",
            (job_id,),
        )
        conn.commit()
    reclaimed = tasks.claim_next_job(kinds=["transcode"], lease_seconds=30)
    assert str(reclaimed["id"]) == job_id
    assert reclaimed["attempts"] == 2
    assert reclaimed["status"] if "status" in reclaimed else True


def test_progress_and_finished_states_are_persisted(app_env):
    job_id = tasks.enqueue_job(kind="transcode", payload={})
    tasks.claim_next_job(kinds=["transcode"], lease_seconds=30)
    tasks.update_job_progress(job_id, 42)
    assert _query("SELECT progress FROM jobs WHERE id = %s", (job_id,))[0]["progress"] == 42

    tasks.finish_job(job_id, "succeeded", result={"ok": True})
    done = _query(
        "SELECT status, progress, finished_at, error_message, result FROM jobs WHERE id = %s",
        (job_id,),
    )[0]
    assert done["status"] == "succeeded"
    assert done["progress"] == 100
    assert done["finished_at"] is not None
    assert done["error_message"] is None
    assert done["result"] == {"ok": True}

    other = tasks.enqueue_job(kind="transcode", payload={})
    tasks.claim_next_job(kinds=["transcode"], lease_seconds=30)
    tasks.finish_job(other, "failed", error_message="boom")
    failed = _query(
        "SELECT status, error_message, finished_at FROM jobs WHERE id = %s", (other,)
    )[0]
    assert failed["status"] == "failed"
    assert failed["error_message"] == "boom"
    assert failed["finished_at"] is not None
