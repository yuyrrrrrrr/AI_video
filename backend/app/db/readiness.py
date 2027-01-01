from dataclasses import dataclass

import psycopg

from app.config import Settings


def normalize_dsn(database_url: str) -> str:
    """把 SQLAlchemy 风格的 postgresql+psycopg:// 转成 libpq 可识别的 DSN。

    Windows 上 localhost 常先解析到 ::1，而本地 Docker PostgreSQL 只绑定 127.0.0.1，
    每次连接会白等约 2 秒才回退 IPv4；这里统一改写为 127.0.0.1。
    """
    dsn = database_url.replace("postgresql+psycopg://", "postgresql://")
    return dsn.replace("@localhost:", "@127.0.0.1:").replace("@localhost/", "@127.0.0.1/")


@dataclass(frozen=True)
class DatabaseReadiness:
    ok: bool
    migrations: list[str]
    detail: str | None = None


def check_database_readiness(settings: Settings) -> DatabaseReadiness:
    try:
        with psycopg.connect(normalize_dsn(settings.database_url), connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
                cur.execute("SELECT name FROM schema_migrations ORDER BY name")
                migrations = [row[0] for row in cur.fetchall()]
    except Exception as exc:  # 数据库不可达或未迁移（schema_migrations 不存在）
        return DatabaseReadiness(ok=False, migrations=[], detail=type(exc).__name__)

    if not migrations:
        return DatabaseReadiness(ok=False, migrations=[], detail="migrations_not_applied")
    return DatabaseReadiness(ok=True, migrations=migrations)
