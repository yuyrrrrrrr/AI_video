import psycopg

from app.db.readiness import normalize_dsn
from app.scripts.migrate import apply_migrations
from app.tests.conftest import create_temp_database, drop_temp_database


def test_migrations_apply_idempotently():
    admin, db_name, test_dsn = create_temp_database()
    try:
        first = apply_migrations(test_dsn)
        assert first == [
            "001_init_schema.sql",
            "002_seed_defaults.sql",
            "003_agent_tables.sql",
            "004_draft_subtitle_source.sql",
        ]

        second = apply_migrations(test_dsn)
        assert second == []

        with psycopg.connect(normalize_dsn(test_dsn)) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT name FROM schema_migrations ORDER BY name")
                assert [row[0] for row in cur.fetchall()] == first
                for table in (
                    "projects",
                    "source_clips",
                    "jobs",
                    "draft_segments",
                    "llm_call_logs",
                    "llm_routing",
                    "topics",
                    "scripts",
                    "distribution_posts",
                ):
                    cur.execute("SELECT to_regclass(%s)", (table,))
                    assert cur.fetchone()[0] is not None
                cur.execute("SELECT primary_provider, backup_provider FROM llm_routing WHERE id = 1")
                assert cur.fetchone() == ("qwen", "doubao")
    finally:
        drop_temp_database(admin, db_name)
