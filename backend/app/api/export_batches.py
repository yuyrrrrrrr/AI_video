from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.clips import _iter_file
from app.service import export_batches as batch_service

router = APIRouter(tags=["export-batches"])


class BatchCreateRequest(BaseModel):
    draft_ids: list[UUID] = []


@router.post("/projects/{project_id}/export-batches", status_code=202)
def create_export_batch(project_id: UUID, payload: BatchCreateRequest):
    """多选草稿创建批量导出批次（逐条渲染成片后打包 zip）。"""
    return batch_service.create_batch(project_id, [str(draft_id) for draft_id in payload.draft_ids])


@router.get("/projects/{project_id}/export-batches")
def list_export_batches(project_id: UUID):
    return batch_service.list_batches(project_id)


@router.get("/export-batches/{batch_id}")
def get_export_batch(batch_id: UUID):
    """批次状态、进度、部分失败报告与子导出明细。"""
    return batch_service.get_batch(batch_id)


@router.post("/export-batches/{batch_id}/retry")
def retry_export_batch(batch_id: UUID):
    """失败批次重试（仅重排失败的导出）。"""
    return batch_service.retry_batch(batch_id)


@router.get("/export-batches/{batch_id}/download")
def download_export_batch(batch_id: UUID):
    """下载批次 zip。"""
    batch = batch_service.get_batch(batch_id)
    path = batch_service.batch_zip_file(batch)
    size = path.stat().st_size
    return StreamingResponse(
        _iter_file(path, 0, size),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="export-batch-{batch_id}.zip"',
            "Content-Length": str(size),
            "Accept-Ranges": "bytes",
        },
    )
