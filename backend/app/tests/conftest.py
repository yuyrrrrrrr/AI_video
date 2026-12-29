import os
import uuid

import psycopg
import pytest
from psycopg import sql

from app.config import get_settings
from app.db.readiness import normalize_dsn


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def migrated_test_database_url():
    """真实 PostgreSQL 临时测试库：创建 → 迁移 → 用后删除；数据库不可用时跳过。"""
    base_url = (
        os.environ.get("AI_VIDEOS_TEST_DATABASE_URL")
        or os.environ.get("AI_VIDEOS_DATABASE_URL")
        or "postgresql+psycopg://ai_videos:ai_videos@localhost:5444/ai_videos"
    )
    admin_dsn = psycopg.conninfo.make_conninfo(normalize_dsn(base_url), dbname="postgres")
    try:
        admin = psycopg.connect(admin_dsn, connect_timeout=2, autocommit=True)
    except Exception:
        pytest.skip("PostgreSQL 不可用，跳过需要真实数据库的测试")

    db_name = f"ai_videos_test_{uuid.uuid4().hex[:8]}"
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    test_dsn = psycopg.conninfo.make_conninfo(normalize_dsn(base_url), dbname=db_name)
    try:
        yield test_dsn
    finally:
        try:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db_name)))
        finally:
            admin.close()
