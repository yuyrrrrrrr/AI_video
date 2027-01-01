from uuid import uuid4

import psycopg

from app.config import get_settings
from app.db.readiness import normalize_dsn
from app.tests.test_director_agent import (
    drain,
    make_factory,
    seed_project,
)
from app.tests.test_llm_factory import set_llm_env


def generate_single_draft(client, project_id: str, target_duration: int = 15) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/drafts/generate",
        json={"target_duration_seconds": target_duration, "candidate_count": 1},
    )
    assert response.status_code == 202, response.text
    assert drain(make_factory(proofread_lines=[])) == 1
    drafts = client.get(f"/api/v1/projects/{project_id}/drafts").json()
    assert len(drafts) == 1
    return drafts[0]


def subtitle_snapshot(draft: dict) -> list[tuple[float, float, str]]:
    return [(s["start_seconds"], s["end_seconds"], s["text"]) for s in draft["subtitles"]]


def test_adjust_segment_bounds_recomputes_timeline_and_clips_subtitles(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": "店面宣传",
                "highlights": [(0, 15, 90)],
                "lines": [
                    (0.5, 3.0, "第一句"),
                    (4.0, 8.0, "第二句比较长"),
                    (9.0, 12.0, "第三句"),
                ],
            }
        ],
    )
    project_id = seeded["project_id"]
    draft = generate_single_draft(client, project_id)
    draft_id = draft["id"]
    segment_id = draft["segments"][0]["id"]
    assert subtitle_snapshot(draft) == [
        (0.5, 3.0, "第一句"),
        (4.0, 8.0, "第二句比较长"),
        (9.0, 12.0, "第三句"),
    ]

    # 调整结束点：第三句被裁掉，第二句被裁剪到 8→5
    trimmed = client.patch(
        f"/api/v1/drafts/{draft_id}/segments/{segment_id}",
        json={"source_end_seconds": 5.0},
    )
    assert trimmed.status_code == 200, trimmed.text
    body = trimmed.json()
    assert body["total_duration_seconds"] == 5.0
    assert subtitle_snapshot(body) == [
        (0.5, 3.0, "第一句"),
        (4.0, 5.0, "第二句比较长"),
    ]
    # 持久化：重新读取草稿一致
    fetched = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert subtitle_snapshot(fetched) == subtitle_snapshot(body)

    # 只调整起始点（部分更新，结束点保持 5.0）
    shifted = client.patch(
        f"/api/v1/drafts/{draft_id}/segments/{segment_id}",
        json={"source_start_seconds": 4.5},
    )
    assert shifted.status_code == 200
    assert shifted.json()["total_duration_seconds"] == 0.5
    assert subtitle_snapshot(shifted.json()) == [(0.0, 0.5, "第二句比较长")]

    # 非法值被拒绝
    for payload in (
        {"source_end_seconds": 99.0},  # 超出素材时长
        {"source_start_seconds": -1.0},  # 负数
        {"source_start_seconds": 8.0, "source_end_seconds": 6.0},  # 起始 >= 结束
        {"source_start_seconds": 0.0, "source_end_seconds": 0.1},  # 短于最短选段
    ):
        bad = client.patch(f"/api/v1/drafts/{draft_id}/segments/{segment_id}", json=payload)
        assert bad.status_code == 400, payload
        assert bad.json()["error"]["code"] == "invalid_segment"
    assert (
        client.patch(
            f"/api/v1/drafts/{draft_id}/segments/999999", json={"source_end_seconds": 3.0}
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/drafts/{uuid4()}/segments/{segment_id}", json={"source_end_seconds": 3.0}
        ).status_code
        == 404
    )


def test_add_delete_reorder_segments_recomputes_and_handles_category(client, app_env, monkeypatch):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": "知识科普",
                "highlights": [(0, 8, 90)],
                "lines": [(0.5, 3.0, "A第一句")],
            },
            {
                "category": "店面宣传",
                "highlights": [(0, 8, 80)],
                "lines": [(0.5, 4.0, "B第一句")],
            },
        ],
    )
    project_id = seeded["project_id"]
    clip_a, clip_b = seeded["clip_ids"]
    draft = generate_single_draft(client, project_id)
    draft_id = draft["id"]
    seg_a, seg_b = draft["segments"]
    assert (seg_a["clip_id"], seg_b["clip_id"]) == (clip_a, clip_b)
    # 8s 知识科普 + 8s 店面宣传 平票 → 保守取知识科普，带科普提示语
    assert draft["content_category"] == "知识科普"
    assert draft["category_source"] == "llm"
    assert draft["includes_disclaimer"] is True
    assert draft["total_duration_seconds"] == 16.0

    # 在开头插入素材 B 的 1–3 秒片段
    added = client.post(
        f"/api/v1/drafts/{draft_id}/segments",
        json={
            "clip_id": clip_b,
            "source_start_seconds": 1.0,
            "source_end_seconds": 3.0,
            "position_index": 0,
        },
    )
    assert added.status_code == 200, added.text
    added_draft = added.json()
    assert [seg["order_index"] for seg in added_draft["segments"]] == [0, 1, 2]
    assert [seg["clip_id"] for seg in added_draft["segments"]] == [clip_b, clip_a, clip_b]
    assert added_draft["total_duration_seconds"] == 18.0
    new_seg_id = added_draft["segments"][0]["id"]
    assert subtitle_snapshot(added_draft) == [
        (0.0, 2.0, "B第一句"),
        (2.5, 5.0, "A第一句"),
        (10.5, 14.0, "B第一句"),
    ]

    # 调整顺序：A → 旧 B → 新 B（两阶段更新不撞唯一约束）
    reordered = client.patch(
        f"/api/v1/drafts/{draft_id}/segments/order",
        json={"segment_ids": [seg_a["id"], seg_b["id"], new_seg_id]},
    )
    assert reordered.status_code == 200, reordered.text
    ordered = reordered.json()
    assert [seg["id"] for seg in ordered["segments"]] == [seg_a["id"], seg_b["id"], new_seg_id]
    assert [seg["order_index"] for seg in ordered["segments"]] == [0, 1, 2]
    assert ordered["total_duration_seconds"] == 18.0
    assert subtitle_snapshot(ordered) == [
        (0.5, 3.0, "A第一句"),
        (8.5, 12.0, "B第一句"),
        (16.0, 18.0, "B第一句"),
    ]
    for bad_order in (
        [seg_a["id"], seg_b["id"]],  # 缺选段
        [seg_a["id"], seg_b["id"], seg_b["id"]],  # 重复
        [seg_a["id"], seg_b["id"], 999999],  # 未知
    ):
        bad = client.patch(
            f"/api/v1/drafts/{draft_id}/segments/order", json={"segment_ids": bad_order}
        )
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "invalid_segment_order"

    # 删除新插入的选段 → 回到 2 段
    after_delete = client.delete(f"/api/v1/drafts/{draft_id}/segments/{new_seg_id}")
    assert after_delete.status_code == 200
    two_segments = after_delete.json()
    assert [seg["id"] for seg in two_segments["segments"]] == [seg_a["id"], seg_b["id"]]
    assert [seg["order_index"] for seg in two_segments["segments"]] == [0, 1]
    assert two_segments["total_duration_seconds"] == 16.0

    # 删除知识科普选段 A，只剩店面宣传 B：分类重算为店面宣传，不再含科普提示语
    only_b = client.delete(f"/api/v1/drafts/{draft_id}/segments/{seg_a['id']}")
    assert only_b.status_code == 200
    final = only_b.json()
    assert [seg["id"] for seg in final["segments"]] == [seg_b["id"]]
    assert final["content_category"] == "店面宣传"
    assert final["category_source"] == "llm"
    assert final["includes_disclaimer"] is False
    assert subtitle_snapshot(final) == [(0.5, 4.0, "B第一句")]

    # 至少保留一个选段
    last = client.delete(f"/api/v1/drafts/{draft_id}/segments/{seg_b['id']}")
    assert last.status_code == 400
    assert last.json()["error"]["code"] == "draft_requires_segment"

    # 非法新增
    bad_adds = [
        ({"clip_id": clip_b, "source_start_seconds": 0, "source_end_seconds": 99}, 400, "invalid_segment"),
        ({"clip_id": clip_b, "source_start_seconds": 0, "source_end_seconds": 2, "position_index": 9}, 400, "invalid_segment_position"),
        ({"clip_id": str(uuid4()), "source_start_seconds": 0, "source_end_seconds": 2}, 404, "clip_not_found"),
    ]
    for payload, status, code in bad_adds:
        response = client.post(f"/api/v1/drafts/{draft_id}/segments", json=payload)
        assert response.status_code == status, payload
        assert response.json()["error"]["code"] == code

    # 不属于该项目的素材 / 未就绪素材被拒绝
    other = seed_project(
        client,
        clips=[{"category": "店面宣传", "highlights": [(0, 8, 80)], "lines": []}],
    )
    foreign = client.post(
        f"/api/v1/drafts/{draft_id}/segments",
        json={"clip_id": other["clip_ids"][0], "source_start_seconds": 0, "source_end_seconds": 2},
    )
    assert foreign.status_code == 404
    not_ready_clip = str(uuid4())
    with psycopg.connect(normalize_dsn(get_settings().database_url)) as conn:
        conn.execute(
            "INSERT INTO source_clips (id, project_id, original_filename, status, duration_seconds) "
            "VALUES (%s, %s, 'pending.mp4', 'uploaded', 20)",
            (not_ready_clip, project_id),
        )
        conn.commit()
    not_ready = client.post(
        f"/api/v1/drafts/{draft_id}/segments",
        json={"clip_id": not_ready_clip, "source_start_seconds": 0, "source_end_seconds": 2},
    )
    assert not_ready.status_code == 409
    assert not_ready.json()["error"]["code"] == "clip_not_ready"


def test_edit_subtitle_text_persists_and_survives_timeline_recompute(
    client, app_env, monkeypatch
):
    set_llm_env(monkeypatch)
    seeded = seed_project(
        client,
        clips=[
            {
                "category": "店面宣传",
                "highlights": [(0, 10, 90)],
                "lines": [
                    (0.5, 3.0, "原始字幕一"),
                    (4.0, 7.0, "原始字幕二"),
                ],
            }
        ],
    )
    project_id = seeded["project_id"]
    clip_id = seeded["clip_ids"][0]
    draft = generate_single_draft(client, project_id)
    draft_id = draft["id"]
    segment_id = draft["segments"][0]["id"]
    first_sub, second_sub = draft["subtitles"]

    edited = client.patch(
        f"/api/v1/drafts/{draft_id}/subtitles/{first_sub['id']}",
        json={"text": "  人工改字一  "},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["subtitles"][0]["text"] == "人工改字一"
    assert client.get(f"/api/v1/drafts/{draft_id}").json()["subtitles"][0]["text"] == "人工改字一"

    blank = client.patch(
        f"/api/v1/drafts/{draft_id}/subtitles/{second_sub['id']}", json={"text": "   "}
    )
    assert blank.status_code == 422
    missing = client.patch(
        f"/api/v1/drafts/{draft_id}/subtitles/999999", json={"text": "x"}
    )
    assert missing.status_code == 404

    # 调整选段起始点 → 时间轴重算：人工编辑的字幕文本按来源血缘保留
    trimmed = client.patch(
        f"/api/v1/drafts/{draft_id}/segments/{segment_id}",
        json={"source_start_seconds": 2.0},
    )
    assert trimmed.status_code == 200
    assert subtitle_snapshot(trimmed.json()) == [
        (0.0, 1.0, "人工改字一"),
        (2.0, 5.0, "原始字幕二"),
    ]

    # 再增加同一素材的前段选段 → 仍保留人工编辑文本
    added = client.post(
        f"/api/v1/drafts/{draft_id}/segments",
        json={
            "clip_id": clip_id,
            "source_start_seconds": 0.0,
            "source_end_seconds": 2.0,
            "position_index": 0,
        },
    )
    assert added.status_code == 200, added.text
    assert subtitle_snapshot(added.json()) == [
        (0.5, 2.0, "人工改字一"),
        (2.0, 3.0, "人工改字一"),
        (4.0, 7.0, "原始字幕二"),
    ]
