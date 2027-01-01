import json
from uuid import uuid4

import httpx
import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.core.llmfactory import LLMFactory, OpenAICompatibleAdapter
from app.db.readiness import normalize_dsn
from app.tests.test_director_agent import seed_project
from app.tests.test_export import insert_draft
from app.tests.test_llm_factory import ok_response, set_llm_env

PLATFORMS = ("douyin", "xiaohongshu", "shipinhao")


def material(platform: str, *, suffix: str = "") -> dict:
    return {
        "platform": platform,
        "title": f"{platform}标题{suffix}",
        "body": f"{platform}正文文案{suffix}",
        "hashtags": [f"#{platform}", "#中医养生"],
        "cover_suggestion": f"{platform}封面建议",
        "schedule_suggestion": f"{platform}建议发布时间",
    }


def default_posts() -> list[dict]:
    return [material(platform) for platform in PLATFORMS]


def make_factory(*, posts=None, fail=False, outbound: list[dict] | None = None) -> LLMFactory:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if outbound is not None:
            outbound.append(body)
        if fail:
            return httpx.Response(500, text="down")
        payload = {"posts": default_posts() if posts is None else posts}
        return ok_response(json.dumps(payload, ensure_ascii=False), model="qwen3-vl-plus")

    adapter = OpenAICompatibleAdapter(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return LLMFactory(adapter, sleeper=lambda _d: None, jitter=lambda: 0.0)


def patch_factory(monkeypatch, factory: LLMFactory) -> None:
    import app.api.distribution as distribution_api

    monkeypatch.setattr(distribution_api, "get_llm_factory", lambda: factory)


def seed_export(client, *, status: str = "succeeded", category: str = "知识科普") -> str:
    seeded = seed_project(
        client,
        clips=[
            {
                "filename": "艾灸房实拍.mp4",
                "category": category,
                "highlights": [(0, 8, 90)],
                "lines": [(0.5, 3.0, "欢迎到店参观艾灸房")],
            }
        ],
    )
    project_id = seeded["project_id"]
    clip_id = seeded["clip_ids"][0]
    draft_id = insert_draft(
        project_id,
        segments=[(clip_id, 0.0, 1.5)],
        subtitles=[(0.2, 1.2, "欢迎到店参观艾灸房")],
        category=category,
    )
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        row = conn.execute(
            "INSERT INTO exports (project_id, draft_id, status, progress, output_path) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (
                project_id,
                draft_id,
                status,
                100 if status == "succeeded" else 0,
                "exports/fake/final.mp4" if status == "succeeded" else None,
            ),
        ).fetchone()
        conn.commit()
    return str(row["id"])


def post_count(export_id: str) -> int:
    with psycopg.connect(normalize_dsn(get_settings().database_url)) as conn:
        return conn.execute(
            "SELECT count(*) FROM distribution_posts WHERE export_id = %s", (export_id,)
        ).fetchone()[0]


def test_generate_distribution_creates_three_platform_posts_with_context(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    export_id = seed_export(client)
    outbound: list[dict] = []
    patch_factory(monkeypatch, make_factory(outbound=outbound))

    response = client.post(f"/api/v1/exports/{export_id}/distribution/generate")
    assert response.status_code == 200, response.text
    posts = response.json()["posts"]
    assert [post["platform"] for post in posts] == list(PLATFORMS)
    for post in posts:
        assert post["id"]
        assert post["export_id"] == export_id
        assert post["title"] and post["body"]
        assert isinstance(post["hashtags"], list) and post["hashtags"]
        assert all(isinstance(tag, str) for tag in post["hashtags"])
        assert post["cover_suggestion"]
        assert post["schedule_suggestion"]
        assert post["status"] == "pending"
        assert post["published_url"] is None
        assert post["failure_reason"] is None
        assert post["published_at"] is None

    # 提示词带成片上下文（字幕 / 内容分类 / 项目名）
    user_prompt = outbound[0]["messages"][1]["content"]
    assert "欢迎到店参观艾灸房" in user_prompt
    assert "知识科普" in user_prompt
    assert "编导测试项目" in user_prompt
    for platform in PLATFORMS:
        assert platform in user_prompt

    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        rows = conn.execute(
            "SELECT * FROM llm_call_logs WHERE capability = 'distribution.copy'"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["prompt_version"] == "copy.v1"

    listed = client.get(f"/api/v1/exports/{export_id}/distribution").json()
    assert [post["platform"] for post in listed] == list(PLATFORMS)
    assert [post["id"] for post in listed] == [post["id"] for post in posts]
    assert post_count(export_id) == 3


def test_generate_requires_succeeded_export_and_failure_does_not_overwrite(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    pending_export = seed_export(client, status="pending")
    patch_factory(monkeypatch, make_factory())
    not_succeeded = client.post(f"/api/v1/exports/{pending_export}/distribution/generate")
    assert not_succeeded.status_code == 409
    assert not_succeeded.json()["error"]["code"] == "export_not_succeeded"
    assert "导出成功" in not_succeeded.json()["error"]["message"]
    assert client.get(f"/api/v1/exports/{pending_export}/distribution").json() == []

    failed_export = seed_export(client, status="failed")
    assert (
        client.post(f"/api/v1/exports/{failed_export}/distribution/generate").status_code == 409
    )
    assert (
        client.post(f"/api/v1/exports/{uuid4()}/distribution/generate").status_code == 404
    )
    assert client.get(f"/api/v1/exports/{uuid4()}/distribution").status_code == 404

    export_id = seed_export(client)
    # 大模型全部失败（兜底占位）：不落库，返回明确可重试失败
    patch_factory(monkeypatch, make_factory(fail=True))
    failed = client.post(f"/api/v1/exports/{export_id}/distribution/generate")
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "distribution_failed"
    assert "失败" in failed.json()["error"]["message"]
    assert post_count(export_id) == 0

    # 平台缺一不可（模型输出不完整）：同样不落库
    patch_factory(monkeypatch, make_factory(posts=[material("douyin")]))
    incomplete = client.post(f"/api/v1/exports/{export_id}/distribution/generate")
    assert incomplete.status_code == 503
    assert post_count(export_id) == 0

    # 先生成成功版本，再让重新生成失败 → 既有物料不被覆盖
    patch_factory(monkeypatch, make_factory())
    assert client.post(f"/api/v1/exports/{export_id}/distribution/generate").status_code == 200
    before = client.get(f"/api/v1/exports/{export_id}/distribution").json()
    patch_factory(monkeypatch, make_factory(fail=True))
    regenerate_failed = client.post(f"/api/v1/exports/{export_id}/distribution/generate")
    assert regenerate_failed.status_code == 503
    after = client.get(f"/api/v1/exports/{export_id}/distribution").json()
    assert [post["title"] for post in after] == [post["title"] for post in before]
    assert post_count(export_id) == 3


def test_regenerate_overwrites_materials_resets_status_and_keeps_records(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    export_id = seed_export(client)
    patch_factory(monkeypatch, make_factory())
    first = client.post(f"/api/v1/exports/{export_id}/distribution/generate").json()["posts"]
    ids_before = {post["platform"]: post["id"] for post in first}
    douyin = next(post for post in first if post["platform"] == "douyin")
    xiaohongshu = next(post for post in first if post["platform"] == "xiaohongshu")

    published = client.patch(
        f"/api/v1/distribution-posts/{douyin['id']}",
        json={"status": "published", "published_url": "https://www.douyin.com/video/123"},
    )
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    marked_failed = client.patch(
        f"/api/v1/distribution-posts/{xiaohongshu['id']}",
        json={"status": "failed", "failure_reason": "审核未通过"},
    )
    assert marked_failed.status_code == 200

    # 重新生成：覆盖物料字段，状态重置 pending，清空 published_url / failure_reason，记录行保留
    patch_factory(
        monkeypatch,
        make_factory(posts=[material(platform, suffix="新") for platform in PLATFORMS]),
    )
    regenerated = client.post(f"/api/v1/exports/{export_id}/distribution/generate")
    assert regenerated.status_code == 200, regenerated.text
    posts = regenerated.json()["posts"]
    assert {post["platform"]: post["id"] for post in posts} == ids_before
    for post in posts:
        assert post["title"].endswith("新")
        assert post["body"].endswith("新")
        assert post["status"] == "pending"
        assert post["published_url"] is None
        assert post["published_at"] is None
        assert post["failure_reason"] is None
    assert post_count(export_id) == 3

    # 数据库层唯一约束 (export_id, platform)
    with psycopg.connect(normalize_dsn(get_settings().database_url)) as conn:
        try:
            conn.execute(
                "INSERT INTO distribution_posts (export_id, platform) VALUES (%s, 'douyin')",
                (export_id,),
            )
            raise AssertionError("应触发唯一约束")
        except psycopg.errors.UniqueViolation:
            conn.rollback()


def test_patch_post_status_transitions_validation_and_rollback(client, app_env, monkeypatch):
    set_llm_env(monkeypatch)
    export_id = seed_export(client)
    patch_factory(monkeypatch, make_factory())
    posts = client.post(f"/api/v1/exports/{export_id}/distribution/generate").json()["posts"]
    post_id = posts[0]["id"]

    # 未填链接标记已发布
    no_url = client.patch(f"/api/v1/distribution-posts/{post_id}", json={"status": "published"})
    assert no_url.status_code == 200
    assert no_url.json()["published_url"] is None
    assert no_url.json()["published_at"] is not None

    # 带链接标记已发布
    with_url = client.patch(
        f"/api/v1/distribution-posts/{post_id}",
        json={"status": "published", "published_url": "  https://example.com/p/1  "},
    )
    assert with_url.status_code == 200
    body = with_url.json()
    assert body["status"] == "published"
    assert body["published_url"] == "https://example.com/p/1"
    assert body["published_at"] is not None
    assert body["failure_reason"] is None

    # 标记失败：带原因，清空链接与发布时间
    failed = client.patch(
        f"/api/v1/distribution-posts/{post_id}",
        json={"status": "failed", "failure_reason": "平台拒审"},
    )
    assert failed.status_code == 200
    failed_body = failed.json()
    assert failed_body["status"] == "failed"
    assert failed_body["failure_reason"] == "平台拒审"
    assert failed_body["published_url"] is None
    assert failed_body["published_at"] is None

    # 回退待发布：可重新标记
    back = client.patch(f"/api/v1/distribution-posts/{post_id}", json={"status": "pending"})
    assert back.status_code == 200
    back_body = back.json()
    assert back_body["status"] == "pending"
    assert back_body["failure_reason"] is None
    assert back_body["published_url"] is None
    assert back_body["published_at"] is None

    # 非法状态值被拒绝
    invalid = client.patch(
        f"/api/v1/distribution-posts/{post_id}", json={"status": "archived"}
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "invalid_status"
    assert "pending" in invalid.json()["error"]["message"]
    assert (
        client.patch(
            f"/api/v1/distribution-posts/{uuid4()}", json={"status": "published"}
        ).status_code
        == 404
    )
