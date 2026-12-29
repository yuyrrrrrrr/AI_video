"""按编号顺序应用 app/scripts/sql 下的 SQL 迁移脚本，并记录到 schema_migrations。

用法：python -m app.scripts.migrate [--database-url postgresql+psycopg://...]
默认读取环境变量 AI_VIDEOS_DATABASE_URL。
"""

import argparse
import os
from pathlib import Path

import psycopg

from app.db.readiness import normalize_dsn

SQL_DIR = Path(__file__).resolve().parent / "sql"
DEFAULT_DSN = "postgresql+psycopg://ai_videos:ai_videos@localhost:5444/ai_videos"
# PostgreSQL advisory lock 键：防止多个进程并发执行迁移
MIGRATION_LOCK_KEY = 753951


def apply_migrations(database_url: str, sql_dir: Path = SQL_DIR) -> list[str]:
    applied: list[str] = []
    with psycopg.connect(normalize_dsn(database_url), autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
            conn.commit()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    name text PRIMARY KEY,
                    applied_at timestamptz NOT NULL DEFAULT now()
                )
                """
            )
            conn.commit()
            for path in sorted(sql_dir.glob("*.sql")):
                cur.execute("SELECT 1 FROM schema_migrations WHERE name = %s", (path.name,))
                if cur.fetchone():
                    continue
                cur.execute(path.read_text(encoding="utf-8"))
                cur.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
                conn.commit()
                applied.append(path.name)
    return applied


def main() -> None:
    parser = argparse.ArgumentParser(description="应用 AI-Videos 数据库迁移脚本")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("AI_VIDEOS_DATABASE_URL", DEFAULT_DSN),
    )
    args = parser.parse_args()
    applied = apply_migrations(args.database_url)
    print("已应用迁移：" + (", ".join(applied) if applied else "无（已是最新）"))


if __name__ == "__main__":
    main()
