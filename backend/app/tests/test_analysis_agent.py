import json
from pathlib import Path

import httpx
from psycopg.rows import dict_row

import psycopg
from app.agents.analysis.utils import heuristic_highlights
from app.config import get_settings
from app.core.llmfactory import LLMFactory, OpenAICompatibleAdapter
from app.db.readiness import normalize_dsn
from app.service.asr import AsrError, AsrSegment
from app.tests.test_llm_factory import ok_response, set_llm_env
from app.worker import run_pending_jobs_once


class FakeAsr:
    """固定返回两段口播字幕的 fake ASR 适配器。"""

    def __init__(self, segments: list[AsrSegment] | None = None, error: Exception | None = None):
        self._segments = segments or [
            AsrSegment(1.0, 4.0, "欢迎来到中医养生馆，今天介绍艾灸的好处。"),
            AsrSegment(6.0, 9.0, "艾灸可以温经散寒，适合手脚冰凉的人。"),
        ]
        self._error = error
        self.calls = 0

    def transcribe(self, wav_path):
        self.calls += 1
        assert Path(wav_path).exists()
        if self._error is not None:
            raise self._error
        return list(self._segments)


class FailingAsr:
    def transcribe(self, wav_path):
        raise AsrError("FunASR 不可用")


def make_llm_factory(
    *,
    highlight_items: list[dict] | None = None,
    category: str = "店面宣传",
    fail: bool = False,
    outbound_log: list[dict] | None = None,
) -> LLMFactory:
    items = highlight_items or [
        {
            "clip_id": "from-model",
            "start_seconds": 1.0,
            "end_seconds": 4.0,
            "score": 92,
            "reason": "口播清晰，介绍了艾灸好处",
        }
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if outbound_log is not None:
            outbound_log.append(body)
        if fail:
            return httpx.Response(500, text="down")
        system = body["messages"][0]["content"]
        if "高光" in system:
            content = json.dumps({"items": items}, ensure_ascii=False)
        else:
            content = json.dumps({"category": category, "reason": "介绍了门店服务"}, ensure_ascii=False)
        return ok_response(content, model="qwen3-vl-plus")

    adapter = OpenAICompatibleAdapter(http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return LLMFactory(adapter, sleeper=lambda _d: None, jitter=lambda: 0.0)


def drain(*, detector=None, asr=None, llm_factory=None) -> int:
    processed = 0
    while run_pending_jobs_once(detector=detector, asr_adapter=asr, llm_factory=llm_factory):
        processed += 1
        assert processed < 100
    return processed


def create_project(client) -> str:
    response = client.post("/api/v1/projects", json={"name": "视频分析项目"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload(client, project_id: str, path: Path, needs_masking: bool = False) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/clips",
        files=[("files", (path.name, path.read_bytes(), "video/mp4"))],
        data={"needs_masking": "true" if needs_masking else "false"},
    )
    assert response.status_code == 201, response.text
    return response.json()[0]


def job_rows() -> list[dict]:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        return conn.execute("SELECT * FROM jobs ORDER BY created_at, kind").fetchall()


def log_rows(capability: str | None = None) -> list[dict]:
    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        if capability:
            return conn.execute(
                "SELECT * FROM llm_call_logs WHERE capability = %s ORDER BY attempt, id",
                (capability,),
            ).fetchall()
        return conn.execute("SELECT * FROM llm_call_logs ORDER BY attempt, id").fetchall()


def test_ready_clip_auto_analyzes_and_writes_results(
    client, app_env, sample_videos, monkeypatch
):
    set_llm_env(monkeypatch)
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]
    assert clip["analysis_status"] == "idle"

    outbound: list[dict] = []
    asr = FakeAsr()
    factory = make_llm_factory(category="店面宣传", outbound_log=outbound)

    # transcode → 自动排队 analyze → 一次 workflow 跑完
    assert drain(asr=asr, llm_factory=factory) == 2
    assert asr.calls == 1

    analyzed = client.get(f"/api/v1/clips/{clip_id}").json()
    assert analyzed["status"] == "ready"
    assert analyzed["analysis_status"] == "succeeded"
    assert analyzed["content_category"] == "店面宣传"
    assert analyzed["content_category_source"] == "llm"

    analysis = client.get(f"/api/v1/clips/{clip_id}/analysis").json()
    assert analysis["analysis_status"] == "succeeded"
    assert analysis["degraded"] is False
    texts = [line["text"] for line in analysis["transcript_lines"]]
    assert "".join(texts) == (
        "欢迎来到中医养生馆，今天介绍艾灸的好处。艾灸可以温经散寒，适合手脚冰凉的人。"
    )
    assert all(len(text) <= 16 for text in texts), "字幕行不应超过 16 个字符"
    assert texts[0].startswith("欢迎来到中医养生馆")
    assert analysis["transcript_lines"][0]["start_seconds"] == 1.0
    assert len(analysis["shots"]) >= 1
    assert isinstance(analysis["silences"], list)
    assert len(analysis["highlights"]) == 1
    highlight = analysis["highlights"][0]
    assert highlight["clip_id"] if "clip_id" in highlight else True
    assert highlight["score"] == 92.0
    assert highlight["source"] == "llm"
    assert highlight["reason"] == "口播清晰，介绍了艾灸好处"

    # 关键帧：≤12 张、≤512px JPEG、从工作版本抽取并留在素材目录
    keyframes_dir = app_env / "projects" / project_id / "clips" / clip_id / "keyframes"
    files = sorted(keyframes_dir.glob("*.jpg"))
    assert 1 <= len(files) <= 12
    assert not (keyframes_dir.parent / "asr.wav").exists(), "ASR 临时音频应清理"

    # 调用记录：命名空间能力名 + prompt_version；关键帧只存引用 / 哈希，不存 base64
    highlight_logs = log_rows("analysis.highlight")
    assert [row["prompt_version"] for row in highlight_logs] == ["highlight.v1"]
    payload = highlight_logs[0]["request_payload"]
    assert len(payload["image_refs"]) == len(files)
    assert all(ref["ref"].startswith("keyframes/") and len(ref["sha256"]) == 64 for ref in payload["image_refs"])
    dumped = json.dumps(payload, ensure_ascii=False)
    assert "base64" not in dumped and "data:image" not in dumped
    classify_logs = log_rows("analysis.classify")
    assert [row["prompt_version"] for row in classify_logs] == ["classify.v1"]

    # 出站请求确实带了关键帧图片（data URL）与转写文本
    highlight_request = next(body for body in outbound if "高光" in body["messages"][0]["content"])
    user_content = highlight_request["messages"][1]["content"]
    assert isinstance(user_content, list)
    image_parts = [part for part in user_content if part.get("type") == "image_url"]
    assert len(image_parts) == len(files)
    assert image_parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "艾灸" in user_content[0]["text"]

    analyze_job = next(j for j in job_rows() if j["kind"] == "analyze")
    assert analyze_job["status"] == "succeeded"
    assert analyze_job["result"]["highlight_source"] == "llm"
    assert analyze_job["result"]["category"] == "店面宣传"


def test_masked_clip_analysis_runs_after_mask_with_masked_working_copy(
    client, app_env, sample_videos, fake_face_detector, monkeypatch
):
    set_llm_env(monkeypatch)
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"](), needs_masking=True)
    clip_id = clip["id"]

    processed = drain(
        detector=fake_face_detector, asr=FakeAsr(), llm_factory=make_llm_factory()
    )
    # transcode → mask → analyze（顺序由任务依赖保证）
    assert processed == 3
    assert client.get(f"/api/v1/clips/{clip_id}").json()["analysis_status"] == "succeeded"
    assert not (app_env / "import_tmp" / clip_id).exists(), "打码成功后未打码原件不应残留"
    keyframes_dir = app_env / "projects" / project_id / "clips" / clip_id / "keyframes"
    assert list(keyframes_dir.glob("*.jpg")), "关键帧应从打码版工作副本生成"


def test_llm_failure_falls_back_to_heuristic_highlights_and_knowledge_category(
    client, app_env, sample_videos, monkeypatch
):
    set_llm_env(monkeypatch)
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]
    asr = FakeAsr()

    assert drain(asr=asr, llm_factory=make_llm_factory(fail=True)) == 2

    analyzed = client.get(f"/api/v1/clips/{clip_id}").json()
    assert analyzed["analysis_status"] == "succeeded"
    assert analyzed["content_category"] == "知识科普"
    assert analyzed["content_category_source"] == "fallback"

    analysis = client.get(f"/api/v1/clips/{clip_id}/analysis").json()
    assert analysis["degraded"] is True
    assert analysis["highlights"], "应返回启发式高光选段"
    assert all(item["source"] == "heuristic" for item in analysis["highlights"])
    first_snapshot = [
        (h["start_seconds"], h["end_seconds"], h["score"], h["reason"]) for h in analysis["highlights"]
    ]

    # 重新分析：启发式结果确定可复现
    retrigger = client.post(f"/api/v1/clips/{clip_id}/analyze")
    assert retrigger.status_code == 200
    assert retrigger.json()["analysis_status"] == "pending"
    assert drain(asr=asr, llm_factory=make_llm_factory(fail=True)) == 1
    again = client.get(f"/api/v1/clips/{clip_id}/analysis").json()
    assert [
        (h["start_seconds"], h["end_seconds"], h["score"], h["reason"]) for h in again["highlights"]
    ] == first_snapshot

    # 兜底也写入调用记录（attempt_kind=fallback）
    for capability in ("analysis.highlight", "analysis.classify"):
        kinds = [row["attempt_kind"] for row in log_rows(capability)]
        assert "fallback" in kinds


def test_invalid_semantic_highlights_from_model_fall_back_to_heuristic(
    client, app_env, sample_videos, monkeypatch
):
    set_llm_env(monkeypatch)
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]
    bad_items = [
        {"clip_id": "x", "start_seconds": 50.0, "end_seconds": 40.0, "score": 99, "reason": "越界"}
    ]
    assert drain(asr=FakeAsr(), llm_factory=make_llm_factory(highlight_items=bad_items)) == 2
    analysis = client.get(f"/api/v1/clips/{clip_id}/analysis").json()
    assert all(item["source"] == "heuristic" for item in analysis["highlights"])
    assert analysis["degraded"] is True
    # 分类仍然走大模型成功路径
    assert client.get(f"/api/v1/clips/{clip_id}").json()["content_category_source"] == "llm"


def test_manual_category_edit_and_reanalysis_preserves_manual(
    client, app_env, sample_videos, monkeypatch
):
    set_llm_env(monkeypatch)
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]
    assert drain(asr=FakeAsr(), llm_factory=make_llm_factory(category="店面宣传")) == 2
    assert client.get(f"/api/v1/clips/{clip_id}").json()["content_category"] == "店面宣传"

    updated = client.patch(
        f"/api/v1/clips/{clip_id}/category", json={"content_category": "顾客体验"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["content_category"] == "顾客体验"
    assert updated.json()["content_category_source"] == "manual"
    assert client.get(f"/api/v1/clips/{clip_id}").json()["content_category_source"] == "manual"

    invalid = client.patch(
        f"/api/v1/clips/{clip_id}/category", json={"content_category": "其他类型"}
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "invalid_category"
    assert "知识科普" in invalid.json()["error"]["message"]

    # 重新分析不会覆盖人工分类
    assert client.post(f"/api/v1/clips/{clip_id}/analyze").status_code == 200
    assert drain(asr=FakeAsr(), llm_factory=make_llm_factory(category="店面宣传")) == 1
    final = client.get(f"/api/v1/clips/{clip_id}").json()
    assert final["content_category"] == "顾客体验"
    assert final["content_category_source"] == "manual"


def test_manual_trigger_conflicts_failure_retry_and_jobs_api(
    client, app_env, sample_videos, monkeypatch
):
    set_llm_env(monkeypatch)
    project_id = create_project(client)
    clip = upload(client, project_id, sample_videos["portrait_20s.mp4"]())
    clip_id = clip["id"]

    not_ready = client.post(f"/api/v1/clips/{clip_id}/analyze")
    assert not_ready.status_code == 409
    assert not_ready.json()["error"]["code"] == "clip_not_ready"

    # ASR 失败：analyze 任务失败，分析状态 failed 可见
    assert drain(asr=FailingAsr()) == 2
    failed = client.get(f"/api/v1/clips/{clip_id}").json()
    assert failed["analysis_status"] == "failed"
    jobs = client.get(f"/api/v1/projects/{project_id}/jobs", params={"kind": "analyze"}).json()
    assert len(jobs) == 1
    assert jobs[0]["status"] == "failed"
    assert "FunASR" in jobs[0]["error_message"]
    assert jobs[0]["id"] and jobs[0]["kind"] == "analyze"

    # 失败后重试成功
    retry = client.post(f"/api/v1/clips/{clip_id}/analyze")
    assert retry.status_code == 200
    assert retry.json()["analysis_status"] == "pending"
    in_progress = client.post(f"/api/v1/clips/{clip_id}/analyze")
    assert in_progress.status_code == 409
    assert in_progress.json()["error"]["code"] == "analysis_in_progress"

    assert drain(asr=FakeAsr(), llm_factory=make_llm_factory()) == 1
    assert client.get(f"/api/v1/clips/{clip_id}").json()["analysis_status"] == "succeeded"
    succeeded = client.get(
        f"/api/v1/projects/{project_id}/jobs", params={"kind": "analyze", "status": "succeeded"}
    ).json()
    assert len(succeeded) == 1

    import uuid as _uuid

    missing = client.get(f"/api/v1/projects/{_uuid.uuid4()}/jobs")
    assert missing.status_code == 404
    assert client.post(f"/api/v1/clips/{_uuid.uuid4()}/analyze").status_code == 404
    assert client.get(f"/api/v1/clips/{_uuid.uuid4()}/analysis").status_code == 404


def test_heuristic_highlights_are_deterministic_and_rank_speech_above_silence():
    candidates = [
        {"start_seconds": 0.0, "end_seconds": 4.0, "text": "欢迎来到中医养生馆，今天介绍艾灸的好处。"},
        {"start_seconds": 10.0, "end_seconds": 12.0, "text": ""},
    ]
    lines = [
        {"line_index": 0, "start_seconds": 0.5, "end_seconds": 3.5, "text": "欢迎来到中医养生馆，今天介绍艾灸的好处。"}
    ]
    silences = [{"start_seconds": 10.0, "end_seconds": 12.0}]

    first = heuristic_highlights("clip-1", candidates, lines, silences)
    second = heuristic_highlights("clip-1", candidates, lines, silences)
    assert first == second
    assert len(first) == 2
    assert first[0]["start_seconds"] == 0.0, "有口播且无静音的片段应排在前"
    assert first[0]["score"] > first[1]["score"]
    assert all(0 <= item["score"] <= 100 for item in first)
    assert all(item["clip_id"] == "clip-1" and "启发式评分" in item["reason"] for item in first)
