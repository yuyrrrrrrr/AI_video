import json
from uuid import uuid4

from app.config import get_settings
from app.service.compliance import DISCLAIMER_TEXT
from app.tests.test_director_agent import seed_project
from app.tests.test_draft_editor import generate_single_draft
from app.tests.test_llm_factory import set_llm_env


def _seed_single_clip_draft(client, monkeypatch, *, lines, category="知识科普", source="llm"):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": category,
                "source": source,
                "highlights": [(0, max(10, lines[-1][1] + 1), 90)],
                "lines": lines,
            }
        ],
    )
    draft = generate_single_draft(client, seeded["project_id"], target_duration=15)
    return seeded, draft


def test_seed_lexicon_exists_and_check_returns_hits_with_risk_and_disclaimer(
    client, app_env, monkeypatch
):
    assert get_settings().compliance_lexicon_path.exists(), "种子违禁词库文件应存在"
    _, draft = _seed_single_clip_draft(
        client,
        monkeypatch,
        lines=[
            (0.5, 3.0, "这个方法可以根治失眠"),
            (4.0, 6.0, "效果最好还能治愈"),
            (6.5, 9.0, "欢迎大家到店体验"),
        ],
    )
    draft_id = draft["id"]

    response = client.get(f"/api/v1/drafts/{draft_id}/compliance")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["requires_ack"] is True
    assert body["acknowledged"] is False
    assert body["can_export"] is False
    assert body["includes_disclaimer"] is True
    assert body["disclaimer_text"] == DISCLAIMER_TEXT

    hits = body["hits"]
    by_term = {(hit["term"], hit["subtitle_index"]): hit for hit in hits}
    assert ("根治", 0) in by_term
    assert ("最好", 1) in by_term
    assert ("治愈", 1) in by_term
    assert by_term[("根治", 0)]["risk_level"] == "forbidden"
    assert by_term[("根治", 0)]["risk_label"] == "禁止类"
    assert by_term[("最好", 1)]["risk_level"] == "warning"
    assert by_term[("最好", 1)]["risk_label"] == "提示类"
    subtitle0 = draft["subtitles"][0]
    assert by_term[("根治", 0)]["start_seconds"] == subtitle0["start_seconds"]
    assert by_term[("根治", 0)]["end_seconds"] == subtitle0["end_seconds"]
    assert by_term[("根治", 0)]["matched_text"] == "根治"

    # 词库可编辑：换一个词库文件后立即生效（实时读取、不缓存）
    lexicon_file = app_env.parent / "custom_lexicon.json"
    lexicon_file.write_text(
        json.dumps({"forbidden": ["体验"], "warning": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setenv("AI_VIDEOS_COMPLIANCE_LEXICON_PATH", str(lexicon_file))
    get_settings.cache_clear()
    changed = client.get(f"/api/v1/drafts/{draft_id}/compliance").json()
    assert [hit["term"] for hit in changed["hits"]] == ["体验"]
    assert changed["hits"][0]["subtitle_index"] == 2
    assert changed["hits"][0]["risk_level"] == "forbidden"


def test_normalization_matches_fullwidth_traditional_homophone_and_skip_chars(
    client, app_env, monkeypatch
):
    _, draft = _seed_single_clip_draft(
        client,
        monkeypatch,
        lines=[
            (0.5, 2.0, "根 治失眠"),
            (2.5, 4.0, "治癒率很高"),
            (4.5, 6.0, "藥到病除"),
            (6.5, 8.0, "包豪效果"),
            (8.5, 10.0, "根啊治好"),
            (10.5, 12.0, "有效率100％"),
        ],
    )
    hits = client.get(f"/api/v1/drafts/{draft['id']}/compliance").json()["hits"]
    found = {(hit["subtitle_index"], hit["term"]) for hit in hits}
    assert (0, "根治") in found, "去空白后应命中「根治」"
    assert (1, "治愈") in found, "繁体「治癒」应命中「治愈」"
    assert (2, "药到病除") in found, "繁体「藥到病除」应命中「药到病除」"
    assert any(index == 3 and term == "包好" for index, term in found), "同音「包豪」应命中「包好」"
    assert (4, "根治") in found, "跳字「根啊治」应命中「根治」"
    assert (5, "100%") in found, "全角「100％」应命中「100%」"


def test_acknowledge_persists_resets_on_edit_and_edit_can_clear_hits(
    client, app_env, monkeypatch
):
    _, draft = _seed_single_clip_draft(
        client,
        monkeypatch,
        lines=[(0.5, 3.0, "可以根治失眠"), (4.0, 6.0, "欢迎到店参观")],
    )
    draft_id = draft["id"]
    sub_violation, sub_normal = draft["subtitles"]

    initial = client.get(f"/api/v1/drafts/{draft_id}/compliance").json()
    assert initial["can_export"] is False

    acknowledged = client.post(f"/api/v1/drafts/{draft_id}/compliance/acknowledge")
    assert acknowledged.status_code == 200, acknowledged.text
    assert acknowledged.json()["acknowledged"] is True
    assert acknowledged.json()["can_export"] is True
    persisted = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert persisted["compliance_acknowledged_at"] is not None
    assert client.get(f"/api/v1/drafts/{draft_id}/compliance").json()["can_export"] is True

    # 改动草稿内容后确认失效，需要重新修改或重新确认
    edited_other = client.patch(
        f"/api/v1/drafts/{draft_id}/subtitles/{sub_normal['id']}",
        json={"text": "欢迎光临门店参观"},
    )
    assert edited_other.status_code == 200
    after_edit = client.get(f"/api/v1/drafts/{draft_id}/compliance").json()
    assert after_edit["acknowledged"] is False
    assert after_edit["can_export"] is False

    # 修改命中字幕去掉违禁词后，无需确认即可导出
    fixed = client.patch(
        f"/api/v1/drafts/{draft_id}/subtitles/{sub_violation['id']}",
        json={"text": "可以帮助改善睡眠质量"},
    )
    assert fixed.status_code == 200
    cleared = client.get(f"/api/v1/drafts/{draft_id}/compliance").json()
    assert cleared["hits"] == []
    assert cleared["requires_ack"] is False
    assert cleared["can_export"] is True


def test_draft_category_manual_toggle_syncs_disclaimer_and_survives_segment_edit(
    client, app_env, monkeypatch
):
    seeded, draft = _seed_single_clip_draft(
        client,
        monkeypatch,
        lines=[(0.5, 3.0, "欢迎到店参观")],
        category="店面宣传",
    )
    draft_id = draft["id"]
    segment_id = draft["segments"][0]["id"]
    assert draft["includes_disclaimer"] is False
    compliance = client.get(f"/api/v1/drafts/{draft_id}/compliance").json()
    assert compliance["includes_disclaimer"] is False
    assert compliance["disclaimer_text"] is None

    to_knowledge = client.patch(
        f"/api/v1/drafts/{draft_id}/category", json={"content_category": "知识科普"}
    )
    assert to_knowledge.status_code == 200, to_knowledge.text
    assert to_knowledge.json()["content_category"] == "知识科普"
    assert to_knowledge.json()["category_source"] == "manual"
    assert to_knowledge.json()["includes_disclaimer"] is True
    compliance = client.get(f"/api/v1/drafts/{draft_id}/compliance").json()
    assert compliance["includes_disclaimer"] is True
    assert compliance["disclaimer_text"] == DISCLAIMER_TEXT

    to_experience = client.patch(
        f"/api/v1/drafts/{draft_id}/category", json={"content_category": "顾客体验"}
    )
    assert to_experience.status_code == 200
    assert to_experience.json()["includes_disclaimer"] is False
    assert client.get(f"/api/v1/drafts/{draft_id}/compliance").json()["disclaimer_text"] is None

    invalid = client.patch(
        f"/api/v1/drafts/{draft_id}/category", json={"content_category": "乱写分类"}
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "invalid_category"
    assert (
        client.patch(f"/api/v1/drafts/{uuid4()}/category", json={"content_category": "知识科普"})
        .status_code
        == 404
    )

    # 手动分类在选段改动重算后仍保留（manual），提示语标志同步
    client.patch(f"/api/v1/drafts/{draft_id}/category", json={"content_category": "知识科普"})
    trimmed = client.patch(
        f"/api/v1/drafts/{draft_id}/segments/{segment_id}",
        json={"source_end_seconds": 7.0},
    )
    assert trimmed.status_code == 200, trimmed.text
    assert trimmed.json()["content_category"] == "知识科普"
    assert trimmed.json()["category_source"] == "manual"
    assert trimmed.json()["includes_disclaimer"] is True
    assert seeded["clip_ids"]


def test_degraded_fallback_category_knowledge_includes_disclaimer(client, app_env, monkeypatch):
    _, draft = _seed_single_clip_draft(
        client,
        monkeypatch,
        lines=[(0.5, 3.0, "艾灸养生知识分享")],
        category="知识科普",
        source="fallback",
    )
    assert draft["content_category"] == "知识科普"
    assert draft["category_source"] == "fallback"
    assert draft["includes_disclaimer"] is True
    compliance = client.get(f"/api/v1/drafts/{draft['id']}/compliance").json()
    assert compliance["includes_disclaimer"] is True
    assert compliance["disclaimer_text"] == DISCLAIMER_TEXT


def test_compliance_endpoints_return_404_for_unknown_draft(client):
    unknown = uuid4()
    assert client.get(f"/api/v1/drafts/{unknown}/compliance").status_code == 404
    assert client.post(f"/api/v1/drafts/{unknown}/compliance/acknowledge").status_code == 404
