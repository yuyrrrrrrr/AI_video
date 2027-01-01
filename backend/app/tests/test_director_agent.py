import json
from uuid import uuid4

import httpx
import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.core.llmfactory import LLMFactory, OpenAICompatibleAdapter
from app.db.readiness import normalize_dsn
from app.tests.test_llm_factory import ok_response, set_llm_env
from app.worker import run_pending_jobs_once


def make_factory(
    *,
    proofread_lines: list[dict] | None = None,
    script_content: str = "【口播脚本】大家好，今天聊聊艾灸。",
    fail: bool = False,
    outbound: list[dict] | None = None,
    raise_if_called: bool = False,
) -> LLMFactory:
    def handler(request: httpx.Request) -> httpx.Response:
        if raise_if_called:
            raise AssertionError("本次流程不应调用大模型")
        body = json.loads(request.content)
        if outbound is not None:
            outbound.append(body)
        if fail:
            return httpx.Response(500, text="down")
        system = body["messages"][0]["content"]
        if "编导" in system:
            content = json.dumps({"content": script_content}, ensure_ascii=False)
        else:
            content = json.dumps({"lines": proofread_lines or []}, ensure_ascii=False)
        return ok_response(content, model="qwen3-vl-plus")

    adapter = OpenAICompatibleAdapter(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return LLMFactory(adapter, sleeper=lambda _d: None, jitter=lambda: 0.0)


def drain(llm_factory=None) -> int:
    processed = 0
    while run_pending_jobs_once(llm_factory=llm_factory):
        processed += 1
        assert processed < 100
    return processed


def seed_project(client, *, clips: list[dict], topic: dict | None = None) -> dict:
    """直接写入已分析好的素材 / 高光 / 字幕（以及可选选题），用于确定性编排测试。"""
    response = client.post("/api/v1/projects", json={"name": "编导测试项目"})
    assert response.status_code == 201, response.text
    project_id = response.json()["id"]
    clip_ids: list[str] = []
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        for index, clip in enumerate(clips):
            clip_id = str(uuid4())
            conn.execute(
                "INSERT INTO source_clips (id, project_id, original_filename, file_path, "
                "duration_seconds, width, height, needs_masking, status, content_category, "
                "content_category_source, analysis_status) "
                "VALUES (%s, %s, %s, %s, %s, 320, 180, false, 'ready', %s, %s, 'succeeded')",
                (
                    clip_id,
                    project_id,
                    clip.get("filename", f"clip{index}.mp4"),
                    f"projects/{project_id}/clips/{clip_id}/working.mp4",
                    clip.get("duration", 20),
                    clip.get("category", "知识科普"),
                    clip.get("source", "llm"),
                ),
            )
            for start, end, score, *rest in clip["highlights"]:
                conn.execute(
                    "INSERT INTO clip_highlights (project_id, clip_id, start_seconds, end_seconds, "
                    "score, reason, source) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (
                        project_id,
                        clip_id,
                        start,
                        end,
                        score,
                        rest[0] if rest else "高光片段",
                        clip.get("highlight_source", "llm"),
                    ),
                )
            for line_index, (start, end, text) in enumerate(clip.get("lines", [])):
                conn.execute(
                    "INSERT INTO transcript_lines (clip_id, line_index, start_seconds, end_seconds, text) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (clip_id, line_index, start, end, text),
                )
            clip_ids.append(clip_id)
        topic_id = None
        if topic is not None:
            topic_id = str(
                conn.execute(
                    "INSERT INTO topics (project_id, title, angle, hook, suggested_category, adopted_at) "
                    "VALUES (%s, %s, %s, %s, %s, now()) RETURNING id",
                    (
                        project_id,
                        topic.get("title", "艾灸体验"),
                        topic.get("angle"),
                        topic.get("hook"),
                        topic.get("category", "知识科普"),
                    ),
                ).fetchone()["id"]
            )
        conn.commit()
    return {"project_id": project_id, "clip_ids": clip_ids, "topic_id": topic_id}


def draft_signature(draft: dict) -> tuple:
    return tuple(
        (seg["clip_id"], seg["source_start_seconds"], seg["source_end_seconds"])
        for seg in draft["segments"]
    )


def latest_generate_job(client, project_id: str) -> dict:
    jobs = client.get(
        f"/api/v1/projects/{project_id}/jobs", params={"kind": "generate_drafts"}
    ).json()
    assert jobs, "应存在 generate_drafts 任务"
    return jobs[0]


def director_script_logs() -> list[dict]:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        return conn.execute(
            "SELECT * FROM llm_call_logs WHERE capability = 'director.script' ORDER BY id"
        ).fetchall()


def test_generate_drafts_creates_diverse_candidates_within_target_and_persists(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": "店面宣传",
                "highlights": [(0, 8, 90), (10, 18, 80)],
                "lines": [
                    (0.5, 4.0, "欢迎到店参观"),
                    (4.2, 7.5, "看看我们的门店环境"),
                    (10.5, 14.0, "这是我们的艾灸房"),
                    (14.2, 17.8, "环境干净舒适"),
                ],
            },
            {
                "category": "知识科普",
                "highlights": [(0, 7, 85), (8, 15, 70)],
                "lines": [
                    (0.5, 3.5, "艾灸可以温经散寒"),
                    (3.8, 6.8, "适合手脚冰凉的人"),
                    (8.5, 11.5, "每天艾灸十五分钟"),
                    (11.8, 14.8, "坚持一周会有改善"),
                ],
            },
        ],
    )
    project_id = seeded["project_id"]

    response = client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": 30, "candidate_count": 3},
    )
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "pending"
    assert response.json()["job_id"]

    assert drain(make_factory(proofread_lines=[])) == 1
    job = latest_generate_job(client, project_id)
    assert job["status"] == "succeeded"
    assert job["result"]["draft_count"] == 3
    assert job["result"]["warning"] is None

    drafts_response = client.get(f"/api/v1/projects/{project_id}/drafts")
    assert drafts_response.status_code == 200
    drafts = drafts_response.json()
    assert len(drafts) == 3

    signatures = {draft_signature(draft) for draft in drafts}
    assert len(signatures) == 3, "候选之间应在选段组合或顺序上有差异"

    for draft in drafts:
        assert draft["target_duration_seconds"] == 30
        assert draft["segments"], "草稿应包含选段"
        assert draft["subtitles"], "草稿应包含字幕"
        assert 29.0 <= draft["total_duration_seconds"] <= 31.0
        assert draft["content_category"] in ("知识科普", "店面宣传", "日常活动展示", "顾客体验")
        assert draft["category_source"] in ("llm", "manual", "fallback")
        assert draft["includes_disclaimer"] is (draft["content_category"] == "知识科普")
        assert [seg["order_index"] for seg in draft["segments"]] == list(
            range(len(draft["segments"]))
        )
        assert [sub["order_index"] for sub in draft["subtitles"]] == list(
            range(len(draft["subtitles"]))
        )
        for sub in draft["subtitles"]:
            assert sub["text"]
            assert sub["end_seconds"] - sub["start_seconds"] >= 0.2
            assert 0 <= sub["start_seconds"] < sub["end_seconds"] <= draft["total_duration_seconds"] + 0.01
        for seg in draft["segments"]:
            assert seg["source_end_seconds"] - seg["source_start_seconds"] >= 1.0

    # 草稿详情接口与列表一致
    detail = client.get(f"/api/v1/drafts/{drafts[0]['id']}")
    assert detail.status_code == 200
    assert draft_signature(detail.json()) == draft_signature(drafts[0])


def test_subtitle_clipping_fragment_drop_and_insufficient_material_warning(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": "店面宣传",
                "highlights": [(5, 10, 88)],
                "lines": [
                    (4.0, 6.0, "跨左边界"),
                    (6.5, 7.5, "中间一句"),
                    (9.85, 12.0, "尾部碎片"),
                ],
            }
        ],
    )
    project_id = seeded["project_id"]
    response = client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": 15, "candidate_count": 1},
    )
    assert response.status_code == 202
    assert drain(make_factory(proofread_lines=[])) == 1

    job = latest_generate_job(client, project_id)
    assert job["status"] == "succeeded"
    assert job["result"]["warning"] and "素材总长不足" in job["result"]["warning"]

    draft = client.get(f"/api/v1/projects/{project_id}/drafts").json()[0]
    assert draft["total_duration_seconds"] == 5.0
    assert draft["segments"] == [
        {
            "id": draft["segments"][0]["id"],
            "clip_id": seeded["clip_ids"][0],
            "order_index": 0,
            "source_start_seconds": 5.0,
            "source_end_seconds": 10.0,
        }
    ]
    subtitles = [(s["start_seconds"], s["end_seconds"], s["text"]) for s in draft["subtitles"]]
    assert subtitles == [
        (0.0, 1.0, "跨左边界"),
        (1.5, 2.5, "中间一句"),
    ], "字幕应按选段裁剪对齐、<0.2 秒尾部碎片丢弃"


def test_script_generate_list_edit_reuse_and_topic_script_guides_arrange(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": "店面宣传",
                "highlights": [(0, 15, 90)],
                "lines": [(0.5, 14.0, "欢迎到店参观环境干净")],
            },
            {
                "category": "知识科普",
                "highlights": [(0, 15, 80)],
                "lines": [(0.5, 14.0, "艾灸可以温经散寒调理身体")],
            },
        ],
        topic={"title": "艾灸调理体验", "hook": "手脚冰凉的看过来"},
    )
    project_id = seeded["project_id"]
    topic_id = seeded["topic_id"]
    clip_a, clip_b = seeded["clip_ids"]

    import app.api.scripts as scripts_api

    outbound: list[dict] = []
    monkeypatch.setattr(
        scripts_api,
        "get_llm_factory",
        lambda: make_factory(script_content="初始脚本：艾灸体验", outbound=outbound),
    )

    generated = client.post(
        f"/api/v1/projects/{project_id}/scripts/generate", json={"topic_id": topic_id}
    )
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["degraded"] is False
    script = body["script"]
    assert script["topic_id"] == topic_id
    assert script["content"] == "初始脚本：艾灸体验"
    assert outbound[0]["messages"][0]["content"].startswith("你是一位经验丰富的短视频编导")
    rows = director_script_logs()
    assert len(rows) == 1
    assert rows[0]["prompt_version"] == "script.v1"
    assert rows[0]["capability"] == "director.script"

    listed = client.get(f"/api/v1/projects/{project_id}/scripts").json()
    assert [item["id"] for item in listed] == [script["id"]]

    blank = client.patch(f"/api/v1/scripts/{script['id']}", json={"content": "   "})
    assert blank.status_code == 422
    edited_content = "人工脚本：温经散寒艾灸调理体验"
    edited = client.patch(
        f"/api/v1/scripts/{script['id']}", json={"content": f"  {edited_content}  "}
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["content"] == edited_content
    assert client.get(f"/api/v1/projects/{project_id}/scripts").json()[0]["content"] == edited_content

    # 无选题：候选 0 选高光分最高的素材 A（90 > 80）
    first = client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": 15, "candidate_count": 1},
    )
    assert first.status_code == 202
    assert drain(make_factory(proofread_lines=[])) == 1
    draft_no_topic = client.get(f"/api/v1/projects/{project_id}/drafts").json()[0]
    assert draft_no_topic["segments"][0]["clip_id"] == clip_a

    # 有选题：复用人工编辑后的脚本（不再调用大模型），编排按脚本关键词匹配素材 B
    logs_before = len(director_script_logs())
    second = client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": 15, "candidate_count": 1, "topic_id": topic_id},
    )
    assert second.status_code == 202, second.text
    assert drain(make_factory(raise_if_called=True)) == 1
    job = latest_generate_job(client, project_id)
    assert job["status"] == "succeeded"
    assert job["result"]["script_id"] == script["id"]
    draft_with_topic = client.get(f"/api/v1/projects/{project_id}/drafts").json()[0]
    assert draft_with_topic["segments"][0]["clip_id"] == clip_b, "人工编辑后的脚本应被编排采用"
    assert len(director_script_logs()) == logs_before, "已有脚本应直接复用，不再调用大模型"


def test_no_topic_proofread_applies_correction_and_falls_back_to_original(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": "知识科普",
                "highlights": [(0, 15, 90)],
                "lines": [(0.5, 14.0, "艾炙可以温经散寒")],
            }
        ],
    )
    project_id = seeded["project_id"]
    clip_id = seeded["clip_ids"][0]

    client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": 15, "candidate_count": 1},
    )
    assert drain(
        make_factory(proofread_lines=[{"clip_id": clip_id, "line_index": 0, "text": "艾灸可以温经散寒"}])
    ) == 1
    draft = client.get(f"/api/v1/projects/{project_id}/drafts").json()[0]
    assert draft["subtitles"][0]["text"] == "艾灸可以温经散寒"
    rows = director_script_logs()
    assert rows[-1]["prompt_version"] == "proofread.v1"
    assert rows[-1]["capability"] == "director.script"

    # 大模型失败：校对回退为原文（不改写语义），任务仍成功并标记降级
    client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": 15, "candidate_count": 1},
    )
    assert drain(make_factory(fail=True)) == 1
    job = latest_generate_job(client, project_id)
    assert job["status"] == "succeeded"
    assert job["result"]["degraded"] is True
    draft = client.get(f"/api/v1/projects/{project_id}/drafts").json()[0]
    assert draft["subtitles"][0]["text"] == "艾炙可以温经散寒"
    assert director_script_logs()[-1]["attempt_kind"] == "fallback"


def test_script_generation_falls_back_to_deterministic_script_when_llm_fails(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": "知识科普",
                "highlights": [(0, 15, 80)],
                "lines": [(0.5, 14.0, "艾灸可以温经散寒")],
            }
        ],
        topic={"title": "秋季艾灸", "hook": "手脚冰凉的看过来", "angle": "从节气切入"},
    )
    import app.api.scripts as scripts_api

    monkeypatch.setattr(scripts_api, "get_llm_factory", lambda: make_factory(fail=True))
    response = client.post(
        f"/api/v1/projects/{seeded['project_id']}/scripts/generate",
        json={"topic_id": seeded["topic_id"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["degraded"] is True
    content = body["script"]["content"]
    assert "手脚冰凉的看过来" in content
    assert "秋季艾灸" in content
    assert "从节气切入" in content
    assert director_script_logs()[-1]["attempt_kind"] == "fallback"


def test_generation_validation_conflicts_and_regenerate_replaces_drafts(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    empty_project = client.post("/api/v1/projects", json={"name": "空项目"}).json()["id"]
    no_analysis = client.post(
        f"/api/v1/projects/{empty_project}/drafts/generate", json={}
    )
    assert no_analysis.status_code == 400
    assert no_analysis.json()["error"]["code"] == "no_analysis_available"

    seeded = seed_project(
        client,
        clips=[
            {
                "category": "店面宣传",
                "highlights": [(0, 15, 90)],
                "lines": [(0.5, 14.0, "欢迎到店参观")],
            }
        ],
    )
    project_id = seeded["project_id"]

    assert (
        client.post(
            f"/api/v1/projects/{project_id}/drafts/generate",
            json={"target_duration_seconds": 20},
        ).json()["error"]["code"]
        == "invalid_target_duration"
    )
    assert (
        client.post(
            f"/api/v1/projects/{project_id}/drafts/generate", json={"candidate_count": 0}
        ).json()["error"]["code"]
        == "invalid_candidate_count"
    )
    assert (
        client.post(
            f"/api/v1/projects/{uuid4()}/drafts/generate", json={}
        ).status_code
        == 404
    )
    bad_topic = client.post(
        f"/api/v1/projects/{project_id}/drafts/generate", json={"topic_id": str(uuid4())}
    )
    assert bad_topic.status_code == 404
    assert bad_topic.json()["error"]["code"] == "topic_not_found"

    first = client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": 15, "candidate_count": 2},
    )
    assert first.status_code == 202
    conflict = client.post(f"/api/v1/projects/{project_id}/drafts/generate", json={})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "draft_generation_in_progress"

    assert drain(make_factory(proofread_lines=[])) == 1
    old_drafts = client.get(f"/api/v1/projects/{project_id}/drafts").json()
    assert len(old_drafts) == 2
    old_ids = {draft["id"] for draft in old_drafts}

    regenerated = client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": 15, "candidate_count": 2},
    )
    assert regenerated.status_code == 202
    assert drain(make_factory(proofread_lines=[])) == 1
    new_drafts = client.get(f"/api/v1/projects/{project_id}/drafts").json()
    assert len(new_drafts) == 2
    assert {draft["id"] for draft in new_drafts}.isdisjoint(old_ids), "重新生成应替换旧候选"
    assert client.get(f"/api/v1/drafts/{next(iter(old_ids))}").status_code == 404

    assert client.get(f"/api/v1/drafts/{uuid4()}").status_code == 404
    assert client.get(f"/api/v1/projects/{uuid4()}/drafts").status_code == 404
    assert client.patch(f"/api/v1/scripts/{uuid4()}", json={"content": "x"}).status_code == 404
    assert (
        client.post(
            f"/api/v1/projects/{project_id}/scripts/generate", json={"topic_id": str(uuid4())}
        ).status_code
        == 404
    )
