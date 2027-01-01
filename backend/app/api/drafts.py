from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from app.service import compliance as compliance_service
from app.service import drafts as draft_service

router = APIRouter(tags=["drafts"])


class DraftGenerateRequest(BaseModel):
    target_duration_seconds: int = 30
    candidate_count: int = 3
    topic_id: UUID | None = None


class SegmentCreateRequest(BaseModel):
    clip_id: UUID
    source_start_seconds: float
    source_end_seconds: float
    position_index: int | None = None


class SegmentUpdateRequest(BaseModel):
    source_start_seconds: float | None = None
    source_end_seconds: float | None = None


class SegmentOrderRequest(BaseModel):
    segment_ids: list[int]


class SubtitleUpdateRequest(BaseModel):
    text: str


class DraftCategoryUpdateRequest(BaseModel):
    content_category: str


@router.post("/projects/{project_id}/drafts/generate", status_code=202)
def generate_drafts(project_id: UUID, payload: DraftGenerateRequest | None = None):
    """为项目排一个编导 agent 的 generate_drafts 任务（目标时长 15/30/60，可选已采用选题）。"""
    payload = payload or DraftGenerateRequest()
    return draft_service.request_draft_generation(
        project_id,
        target_duration_seconds=payload.target_duration_seconds,
        candidate_count=payload.candidate_count,
        topic_id=str(payload.topic_id) if payload.topic_id else None,
    )


@router.get("/projects/{project_id}/drafts")
def list_drafts(project_id: UUID):
    return draft_service.list_drafts(project_id)


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: UUID):
    return draft_service.get_draft(draft_id)


@router.post("/drafts/{draft_id}/segments")
def add_draft_segment(draft_id: UUID, payload: SegmentCreateRequest):
    """在草稿中增加选段（自动重算时间轴与字幕）。"""
    return draft_service.add_draft_segment(
        draft_id,
        clip_id=payload.clip_id,
        source_start_seconds=payload.source_start_seconds,
        source_end_seconds=payload.source_end_seconds,
        position_index=payload.position_index,
    )


@router.patch("/drafts/{draft_id}/segments/order")
def reorder_draft_segments(draft_id: UUID, payload: SegmentOrderRequest):
    """调整选段顺序（两阶段更新 order_index，避免唯一约束中间态冲突）。"""
    return draft_service.reorder_draft_segments(draft_id, payload.segment_ids)


@router.patch("/drafts/{draft_id}/segments/{segment_id}")
def update_draft_segment(draft_id: UUID, segment_id: int, payload: SegmentUpdateRequest):
    """调整某个选段的源起止点（限制在素材时长内）。"""
    return draft_service.update_draft_segment(
        draft_id,
        segment_id,
        source_start_seconds=payload.source_start_seconds,
        source_end_seconds=payload.source_end_seconds,
    )


@router.delete("/drafts/{draft_id}/segments/{segment_id}")
def delete_draft_segment(draft_id: UUID, segment_id: int):
    """删除选段（至少保留一个选段），自动重算时间轴与字幕。"""
    return draft_service.delete_draft_segment(draft_id, segment_id)


@router.get("/drafts/{draft_id}/compliance")
def get_draft_compliance(draft_id: UUID):
    """对草稿最终字幕文本做违禁词 / 敏感词审查，返回命中项、确认状态、能否导出与科普提示语。"""
    return compliance_service.check_draft_compliance(draft_id)


@router.post("/drafts/{draft_id}/compliance/acknowledge")
def acknowledge_draft_compliance(draft_id: UUID):
    """显式确认命中项（确认状态持久化；草稿内容再改动时重置）。"""
    return compliance_service.acknowledge_draft_compliance(draft_id)


@router.patch("/drafts/{draft_id}/category")
def update_draft_category(draft_id: UUID, payload: DraftCategoryUpdateRequest):
    """草稿层手动修改内容分类（来源变 manual），科普提示语开关同步更新。"""
    return draft_service.update_draft_category(draft_id, payload.content_category)


@router.patch("/drafts/{draft_id}/subtitles/{subtitle_id}")
def update_draft_subtitle(draft_id: UUID, subtitle_id: int, payload: SubtitleUpdateRequest):
    """编辑字幕文本（自动保存）。"""
    return draft_service.update_draft_subtitle(draft_id, subtitle_id, payload.text)
