from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.llmfactory import get_llm_factory
from app.service import distribution as distribution_service

router = APIRouter(tags=["distribution"])


class DistributionPostUpdateRequest(BaseModel):
    status: str
    published_url: str | None = None
    failure_reason: str | None = None


@router.post("/exports/{export_id}/distribution/generate")
def generate_distribution(export_id: UUID):
    """为导出成功的成片生成 / 重新生成抖音、小红书、视频号三平台发布物料。"""
    return distribution_service.generate_posts(export_id, llm_factory=get_llm_factory())


@router.get("/exports/{export_id}/distribution")
def list_distribution(export_id: UUID):
    """查看成片的三平台宣发记录。"""
    return distribution_service.list_posts(export_id)


@router.patch("/distribution-posts/{post_id}")
def update_distribution_post(post_id: UUID, payload: DistributionPostUpdateRequest):
    """回填 / 回退发布状态：published（可填成片链接）/ failed（可填失败原因）/ pending（回退待发布）。"""
    return distribution_service.update_post(
        post_id,
        status=payload.status,
        published_url=payload.published_url,
        failure_reason=payload.failure_reason,
    )
