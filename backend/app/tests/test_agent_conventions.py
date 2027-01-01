import json
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg import errors as pg_errors
from psycopg.rows import dict_row

from app.agents.common import (
    ALL_CAPABILITIES,
    CAP_ANALYSIS_CLASSIFY,
    CAP_ANALYSIS_HIGHLIGHT,
    CAP_DISTRIBUTION_COPY,
    CAP_DIRECTOR_SCRIPT,
    CAP_IDEATION_TOPICS,
    CAP_TEST,
    AgentType,
    agent_capability,
    call_agent_llm,
)
from app.config import get_settings
from app.core.llmfactory import LLMFactory, OpenAICompatibleAdapter
from app.db.readiness import normalize_dsn
from app.tests.test_llm_factory import ok_response, set_llm_env


def test_agent_types_and_capability_namespace():
    assert [agent.value for agent in AgentType] == [
        "analysis",
        "director",
        "ideation",
        "distribution",
    ]
    assert agent_capability(AgentType.ANALYSIS, "highlight") == "analysis.highlight"
    assert agent_capability(AgentType.DIRECTOR, "script") == "director.script"
    assert agent_capability(AgentType.IDEATION, "topics") == "ideation.topics"
    assert agent_capability(AgentType.DISTRIBUTION, "copy") == "distribution.copy"
    assert {
        CAP_ANALYSIS_HIGHLIGHT,
        CAP_ANALYSIS_CLASSIFY,
        CAP_DIRECTOR_SCRIPT,
        CAP_IDEATION_TOPICS,
        CAP_DISTRIBUTION_COPY,
        CAP_TEST,
    } == set(ALL_CAPABILITIES)
    assert CAP_TEST == "test"


def test_langgraph_is_available_and_graphs_compile():
    from typing import TypedDict

    from langgraph.graph import END, START, StateGraph

    class DemoState(TypedDict, total=False):
        value: str

    builder = StateGraph(DemoState)
    builder.add_node("noop", lambda state: {"value": state.get("value", "") + "!"})
    builder.add_edge(START, "noop")
    builder.add_edge("noop", END)
    graph = builder.compile()
    assert graph.invoke({"value": "ok"}) == {"value": "ok!"}


def test_call_agent_llm_records_namespaced_capability_and_prompt_version(app_env, monkeypatch):
    set_llm_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return ok_response('{"score": 88, "reason": "不错"}')

    factory = LLMFactory(
        OpenAICompatibleAdapter(http_client=httpx.Client(transport=httpx.MockTransport(handler))),
        sleeper=lambda _d: None,
        jitter=lambda: 0.0,
    )
    result = call_agent_llm(
        agent=AgentType.ANALYSIS,
        node="highlight",
        prompt_version="highlight.v1",
        system_prompt="你是高光评分助手。",
        user_prompt="给候选片段评分。",
        output_schema={
            "type": "object",
            "properties": {"score": {"type": "number"}, "reason": {"type": "string"}},
            "required": ["score", "reason"],
        },
        fallback={"score": 0, "reason": "兜底"},
        llm_factory=factory,
    )
    assert result.success is True
    assert result.data == {"score": 88, "reason": "不错"}

    with psycopg.connect(
        normalize_dsn(get_settings().database_url), row_factory=dict_row
    ) as conn:
        row = conn.execute(
            "SELECT capability, prompt_version, role, success FROM llm_call_logs"
        ).fetchone()
    assert row == {
        "capability": "analysis.highlight",
        "prompt_version": "highlight.v1",
        "role": "primary",
        "success": True,
    }


def test_migration_003_tables_constraints_and_cascades(app_env):
    project_id = str(uuid4())
    clip_id = str(uuid4())
    draft_id = str(uuid4())
    export_id = str(uuid4())
    with psycopg.connect(normalize_dsn(get_settings().database_url)) as conn:
        conn.execute("INSERT INTO projects (id, name) VALUES (%s, 'agent 表')", (project_id,))
        conn.execute(
            "INSERT INTO source_clips (id, project_id, original_filename, status) "
            "VALUES (%s, %s, 'a.mp4', 'ready')",
            (clip_id, project_id),
        )
        conn.execute(
            "INSERT INTO drafts (id, project_id, target_duration_seconds) VALUES (%s, %s, 30)",
            (draft_id, project_id),
        )
        conn.execute(
            "INSERT INTO exports (id, project_id, draft_id, status) VALUES (%s, %s, %s, 'succeeded')",
            (export_id, project_id, draft_id),
        )
        topic_id = conn.execute(
            "INSERT INTO topics (project_id, title, angle, hook, suggested_category, material_hint, reason) "
            "VALUES (%s, '秋季艾灸', '从节气切入', '怕冷的人看过来', '知识科普', '素材1', '应季') RETURNING id",
            (project_id,),
        ).fetchone()[0]
        script_id = conn.execute(
            "INSERT INTO scripts (project_id, topic_id, content) VALUES (%s, %s, '口播脚本全文') RETURNING id",
            (project_id, topic_id),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO distribution_posts (export_id, platform, title, body, hashtags) "
            "VALUES (%s, 'douyin', '标题', '正文', %s::jsonb)",
            (export_id, json.dumps(["#艾灸", "#养生"], ensure_ascii=False)),
        )
        conn.commit()

        # 唯一约束 (export_id, platform)
        with pytest.raises(pg_errors.UniqueViolation):
            conn.execute(
                "INSERT INTO distribution_posts (export_id, platform) VALUES (%s, 'douyin')",
                (export_id,),
            )
        conn.rollback()

        # platform / status / suggested_category CHECK 约束
        with pytest.raises(pg_errors.CheckViolation):
            conn.execute(
                "INSERT INTO distribution_posts (export_id, platform) VALUES (%s, 'weibo')",
                (export_id,),
            )
        conn.rollback()
        with pytest.raises(pg_errors.CheckViolation):
            conn.execute(
                "INSERT INTO topics (project_id, title, suggested_category) VALUES (%s, '坏分类', '其他')",
                (project_id,),
            )
        conn.rollback()

        # 删除选题：脚本 topic_id 置空（ON DELETE SET NULL）
        conn.execute("DELETE FROM topics WHERE id = %s", (topic_id,))
        assert conn.execute(
            "SELECT topic_id FROM scripts WHERE id = %s", (script_id,)
        ).fetchone()[0] is None
        # 删除项目：脚本与宣发记录级联删除
        conn.execute("DELETE FROM projects WHERE id = %s", (project_id,))
        assert conn.execute("SELECT count(*) FROM scripts").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM distribution_posts").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM topics").fetchone()[0] == 0
        conn.commit()
