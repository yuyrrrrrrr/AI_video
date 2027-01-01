import json
from uuid import uuid4

import httpx
import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.core.llmfactory import LLMFactory, OpenAICompatibleAdapter
from app.db.readiness import normalize_dsn
from app.tests.test_director_agent import seed_project
from app.tests.test_llm_factory import ok_response, set_llm_env

TOPIC_POOL = [
    {
        "title": "秋季艾灸体验",
        "angle": "从节气切入",
        "hook": "手脚冰凉的看过来",
        "suggested_category": "知识科普",
        "material_hint": "艾灸房镜头",
        "reason": "应季选题",
    },
    {
        "title": "门店环境打卡",
        "angle": "探店视角",
        "hook": "第一次来别走错",
        "suggested_category": "店面宣传",
        "material_hint": "门店全景",
        "reason": "建立信任",
    },
    {
        "title": "顾客真实反馈",
        "angle": "顾客第一视角",
        "hook": "做完艾灸什么感觉",
        "suggested_category": "顾客体验",
        "material_hint": "顾客体验镜头",
        "reason": "口碑背书",
    },
    {
        "title": "一天的养生馆日常",
        "angle": "工作记录",
        "hook": "开门前我们在忙什么",
        "suggested_category": "日常活动展示",
        "material_hint": "工作花絮",
        "reason": "拉近距离",
    },
    {
        "title": "艾灸小知识",
        "angle": "常见误区",
        "hook": "艾灸越烫越好吗",
        "suggested_category": "知识科普",
        "material_hint": "",
        "reason": "科普干货",
    },
]


def make_factory(*, topics=None, fail=False, outbound: list[dict] | None = None) -> LLMFactory:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if outbound is not None:
            outbound.append(body)
        if fail:
            return httpx.Response(500, text="down")
        payload = {"topics": TOPIC_POOL if topics is None else topics}
        return ok_response(json.dumps(payload, ensure_ascii=False), model="qwen3-vl-plus")

    adapter = OpenAICompatibleAdapter(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return LLMFactory(adapter, sleeper=lambda _d: None, jitter=lambda: 0.0)


def patch_factory(monkeypatch, factory: LLMFactory) -> None:
    import app.api.topics as topics_api

    monkeypatch.setattr(topics_api, "get_llm_factory", lambda: factory)


def create_project(client, name: str = "点子王项目") -> str:
    response = client.post("/api/v1/projects", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def llm_log_rows() -> list[dict]:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        return conn.execute(
            "SELECT * FROM llm_call_logs WHERE capability = 'ideation.topics' ORDER BY id"
        ).fetchall()


def test_generate_topics_with_material_context_and_request_fields(client, app_env, monkeypatch):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "filename": "艾灸房实拍.mp4",
                "category": "知识科普",
                "highlights": [(0, 8, 90)],
                "lines": [(0.5, 3.0, "欢迎到店参观艾灸房")],
            }
        ],
    )
    project_id = seeded["project_id"]
    outbound: list[dict] = []
    patch_factory(monkeypatch, make_factory(outbound=outbound))

    response = client.post(
        f"/api/v1/projects/{project_id}/topics/generate",
        json={
            "store_or_product": "社区中医艾灸馆",
            "target_audience": "手脚冰凉的上班族",
            "focus": "秋季艾灸体验",
            "extra_notes": "突出环境干净和体验感",
            "count": 2,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    topics = body["topics"]
    assert len(topics) == 2
    for topic, expected in zip(topics, TOPIC_POOL[:2]):
        assert topic["id"]
        assert topic["project_id"] == project_id
        assert topic["title"] == expected["title"]
        assert topic["angle"] == expected["angle"]
        assert topic["hook"] == expected["hook"]
        assert topic["suggested_category"] == expected["suggested_category"]
        assert topic["material_hint"] == expected["material_hint"]
        assert topic["reason"] == expected["reason"]
        assert topic["adopted_at"] is None

    # 出站提示词包含请求字段与项目素材分析摘要
    user_prompt = outbound[0]["messages"][1]["content"]
    for fragment in ("社区中医艾灸馆", "手脚冰凉的上班族", "秋季艾灸体验", "突出环境干净和体验感"):
        assert fragment in user_prompt
    assert "艾灸房实拍.mp4" in user_prompt
    assert "欢迎到店参观艾灸房" in user_prompt
    assert "知识科普" in user_prompt

    rows = llm_log_rows()
    assert len(rows) == 1
    assert rows[0]["prompt_version"] == "topics.v1"
    assert rows[0]["capability"] == "ideation.topics"

    listed = client.get(f"/api/v1/projects/{project_id}/topics").json()
    assert [item["id"] for item in listed] == [topic["id"] for topic in reversed(topics)]


def test_generate_topics_without_materials_uses_default_count(client, app_env, monkeypatch):
    set_llm_env(monkeypatch)
    project_id = create_project(client, "还没素材的项目")
    outbound: list[dict] = []
    patch_factory(monkeypatch, make_factory(outbound=outbound))

    response = client.post(f"/api/v1/projects/{project_id}/topics/generate", json={})
    assert response.status_code == 200, response.text
    topics = response.json()["topics"]
    assert len(topics) == 5  # 默认一次 5 条
    user_prompt = outbound[0]["messages"][1]["content"]
    assert "项目尚未上传或分析素材" in user_prompt
    assert "5" in user_prompt

    assert len(client.get(f"/api/v1/projects/{project_id}/topics").json()) == 5

    invalid = client.post(
        f"/api/v1/projects/{project_id}/topics/generate", json={"count": 0}
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "invalid_topic_count"
    too_many = client.post(
        f"/api/v1/projects/{project_id}/topics/generate", json={"count": 11}
    )
    assert too_many.status_code == 400
    assert client.post(f"/api/v1/projects/{uuid4()}/topics/generate", json={}).status_code == 404


def test_llm_failure_or_placeholder_does_not_persist_and_can_retry(client, app_env, monkeypatch):
    set_llm_env(monkeypatch)
    project_id = create_project(client)

    patch_factory(monkeypatch, make_factory(fail=True))
    failed = client.post(
        f"/api/v1/projects/{project_id}/topics/generate", json={"count": 3}
    )
    assert failed.status_code == 503
    error = failed.json()["error"]
    assert error["code"] == "ideation_failed"
    assert "失败" in error["message"] and "重试" in error["message"]
    assert client.get(f"/api/v1/projects/{project_id}/topics").json() == []
    kinds = [row["attempt_kind"] for row in llm_log_rows()]
    assert "fallback" in kinds

    # 空选题（兜底占位）同样不落库并返回明确失败
    patch_factory(monkeypatch, make_factory(topics=[]))
    empty = client.post(f"/api/v1/projects/{project_id}/topics/generate", json={"count": 2})
    assert empty.status_code == 503
    assert empty.json()["error"]["code"] == "ideation_failed"
    assert client.get(f"/api/v1/projects/{project_id}/topics").json() == []

    # 重试成功
    patch_factory(monkeypatch, make_factory())
    retried = client.post(
        f"/api/v1/projects/{project_id}/topics/generate", json={"count": 3}
    )
    assert retried.status_code == 200
    assert len(retried.json()["topics"]) == 3


def test_edit_topic_fields_and_validation(client, app_env, monkeypatch):
    set_llm_env(monkeypatch)
    project_id = create_project(client)
    patch_factory(monkeypatch, make_factory())
    topic = client.post(
        f"/api/v1/projects/{project_id}/topics/generate", json={"count": 1}
    ).json()["topics"][0]
    topic_id = topic["id"]

    updated = client.patch(
        f"/api/v1/topics/{topic_id}",
        json={
            "title": "  改过的标题  ",
            "angle": "新角度",
            "hook": "新钩子",
            "suggested_category": "顾客体验",
            "material_hint": "近景镜头",
            "reason": "新理由",
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["title"] == "改过的标题"
    assert body["angle"] == "新角度"
    assert body["hook"] == "新钩子"
    assert body["suggested_category"] == "顾客体验"
    assert body["material_hint"] == "近景镜头"
    assert body["reason"] == "新理由"
    assert client.get(f"/api/v1/projects/{project_id}/topics").json()[0]["title"] == "改过的标题"

    # 只更新单个字段，其余保持
    partial = client.patch(f"/api/v1/topics/{topic_id}", json={"reason": "只改理由"}).json()
    assert partial["reason"] == "只改理由"
    assert partial["title"] == "改过的标题"

    # 清空建议分类
    cleared = client.patch(f"/api/v1/topics/{topic_id}", json={"suggested_category": None})
    assert cleared.status_code == 200
    assert cleared.json()["suggested_category"] is None

    blank_title = client.patch(f"/api/v1/topics/{topic_id}", json={"title": "   "})
    assert blank_title.status_code == 422
    bad_category = client.patch(
        f"/api/v1/topics/{topic_id}", json={"suggested_category": "乱写分类"}
    )
    assert bad_category.status_code == 400
    assert bad_category.json()["error"]["code"] == "invalid_category"
    assert client.patch(f"/api/v1/topics/{uuid4()}", json={"title": "x"}).status_code == 404


def test_adopt_topic_is_exclusive_idempotent_and_cancellable(client, app_env, monkeypatch):
    set_llm_env(monkeypatch)
    project_id = create_project(client)
    patch_factory(monkeypatch, make_factory())
    topics = client.post(
        f"/api/v1/projects/{project_id}/topics/generate", json={"count": 2}
    ).json()["topics"]
    first_id, second_id = topics[0]["id"], topics[1]["id"]

    adopted = client.post(f"/api/v1/topics/{first_id}/adopt")
    assert adopted.status_code == 200, adopted.text
    first_adopted_at = adopted.json()["adopted_at"]
    assert first_adopted_at is not None

    # 重复采用幂等
    again = client.post(f"/api/v1/topics/{first_id}/adopt")
    assert again.status_code == 200
    assert again.json()["adopted_at"] == first_adopted_at

    # 采用新选题 → 自动清空旧采用（同项目同一时间只采用一条）
    second = client.post(f"/api/v1/topics/{second_id}/adopt")
    assert second.status_code == 200
    assert second.json()["adopted_at"] is not None
    listed = {item["id"]: item for item in client.get(f"/api/v1/projects/{project_id}/topics").json()}
    assert listed[first_id]["adopted_at"] is None
    assert listed[second_id]["adopted_at"] is not None

    # 取消采用（幂等）
    cancelled = client.delete(f"/api/v1/topics/{second_id}/adopt")
    assert cancelled.status_code == 200
    assert cancelled.json()["adopted_at"] is None
    again_cancel = client.delete(f"/api/v1/topics/{second_id}/adopt")
    assert again_cancel.status_code == 200
    assert again_cancel.json()["adopted_at"] is None

    unknown = uuid4()
    assert client.post(f"/api/v1/topics/{unknown}/adopt").status_code == 404
    assert client.delete(f"/api/v1/topics/{unknown}/adopt").status_code == 404
