from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from app.service import drafts as draft_service

router = APIRouter(tags=["drafts"])


class DraftGenerateRequest(BaseModel):
    target_duration_seconds: int = 30
    candidate_count: int = 3
    topic_id: UUID | None = None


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
