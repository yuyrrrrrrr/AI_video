import psycopg

from app.db.readiness import normalize_dsn
from app.scripts.migrate import apply_migrations


def test_migrations_apply_idempotently(migrated_test_database_url):
    first = apply_migrations(migrated_test_database_url)
    assert first == ["001_init_schema.sql", "002_seed_defaults.sql"]

    second = apply_migrations(migrated_test_database_url)
    assert second == []

    with psycopg.connect(normalize_dsn(migrated_test_database_url)) as conn:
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
            ):
                cur.execute("SELECT to_regclass(%s)", (table,))
                assert cur.fetchone()[0] is not None
            cur.execute("SELECT primary_provider, backup_provider FROM llm_routing WHERE id = 1")
            assert cur.fetchone() == ("qwen", "doubao")
