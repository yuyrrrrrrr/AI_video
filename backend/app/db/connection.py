"""PostgreSQL 连接助手：统一把 Settings.database_url 转成 psycopg 连接（字典行）。"""

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.db.readiness import normalize_dsn


def open_connection() -> psycopg.Connection:
    """新建一个字典行连接。推荐用 `with open_connection() as conn:`（正常退出提交，异常回滚，关闭连接）。"""
    return psycopg.connect(
        normalize_dsn(get_settings().database_url),
        row_factory=dict_row,
    )
