from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse

from app.api.clips import _iter_file, _parse_range
from app.service import exports as export_service

router = APIRouter(tags=["exports"])


@router.post("/drafts/{draft_id}/exports", status_code=202)
def request_export(draft_id: UUID):
    """创建单条成片导出任务（合规未确认 / 素材未就绪时返回明确业务错误）。"""
    return export_service.request_export(draft_id)


@router.get("/drafts/{draft_id}/exports")
def list_draft_exports(draft_id: UUID):
    return export_service.list_exports_for_draft(draft_id)


@router.get("/projects/{project_id}/exports")
def list_project_exports(project_id: UUID):
    return export_service.list_exports_for_project(project_id)


@router.get("/exports/{export_id}")
def get_export(export_id: UUID):
    return export_service.get_export(export_id)


@router.post("/exports/{export_id}/retry")
def retry_export(export_id: UUID):
    """导出失败重试。"""
    return export_service.retry_export(export_id)


@router.get("/exports/{export_id}/download")
def download_export(export_id: UUID, request: Request):
    """下载成片（支持 HTTP Range）。"""
    export = export_service.get_export(export_id)
    path = export_service.export_output_file(export)
    file_size = path.stat().st_size
    headers_base = {"Content-Disposition": f'attachment; filename="export-{export_id}.mp4"'}

    range_header = request.headers.get("range")
    if not range_header:
        return StreamingResponse(
            _iter_file(path, 0, file_size),
            status_code=200,
            media_type="video/mp4",
            headers={
                **headers_base,
                "Accept-Ranges": "bytes",
                "Content-Length": str(file_size),
            },
        )
    try:
        start, end = _parse_range(range_header, file_size)
    except ValueError:
        return Response(
            status_code=416,
            headers={**headers_base, "Content-Range": f"bytes */{file_size}"},
        )
    length = end - start + 1
    return StreamingResponse(
        _iter_file(path, start, length),
        status_code=206,
        media_type="video/mp4",
        headers={
            **headers_base,
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Content-Range": f"bytes {start}-{end}/{file_size}",
        },
    )
