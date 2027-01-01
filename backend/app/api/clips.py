from uuid import UUID

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import StreamingResponse

from app.core.exceptions import AppError
from app.models.project import CategoryUpdate, ClipOut, ClipUpdate
from app.service import clips as clip_service
from app.service import storage

router = APIRouter(tags=["clips"])

MEDIA_CHUNK_SIZE = 1024 * 1024


@router.post("/projects/{project_id}/clips", response_model=list[ClipOut], status_code=201)
async def upload_clips(
    project_id: UUID,
    files: list[UploadFile] = File(...),
    needs_masking: list[bool] | None = Form(None),
):
    return await clip_service.upload_clips(project_id, files, needs_masking)


@router.get("/clips/{clip_id}", response_model=ClipOut)
def get_clip(clip_id: UUID):
    return clip_service.get_clip(clip_id)


@router.patch("/clips/{clip_id}", response_model=ClipOut)
def update_clip(clip_id: UUID, payload: ClipUpdate):
    return clip_service.update_clip_masking(clip_id, payload.needs_masking)


@router.delete("/clips/{clip_id}", status_code=204)
def delete_clip(clip_id: UUID) -> Response:
    clip_service.delete_clip(clip_id)
    return Response(status_code=204)


@router.post("/clips/{clip_id}/retry", response_model=ClipOut)
def retry_clip(clip_id: UUID):
    return clip_service.retry_clip(clip_id)


@router.get("/clips/{clip_id}/analysis")
def get_clip_analysis(clip_id: UUID):
    """素材分析结果：转写字幕、镜头、静音、高光选段、内容分类与降级标记。"""
    return clip_service.get_clip_analysis(clip_id)


@router.post("/clips/{clip_id}/analyze", response_model=ClipOut)
def analyze_clip(clip_id: UUID):
    """手动重新触发视频分析（也用于分析失败重试）。"""
    return clip_service.request_analysis(clip_id)


@router.patch("/clips/{clip_id}/category", response_model=ClipOut)
def update_clip_category(clip_id: UUID, payload: CategoryUpdate):
    """手动修改素材内容分类（来源变为 manual）。"""
    return clip_service.update_clip_category(clip_id, payload.content_category)


def _parse_range(range_header: str, file_size: int) -> tuple[int, int]:
    """解析单个字节区间 Range 头，返回闭区间 (start, end)；非法时抛 ValueError。"""
    value = range_header.strip()
    if not value.lower().startswith("bytes="):
        raise ValueError("unsupported range unit")
    spec = value[6:].strip()
    if "," in spec or "-" not in spec:
        raise ValueError("only single range supported")
    start_text, end_text = spec.split("-", 1)
    if start_text == "":
        # bytes=-suffix
        suffix = int(end_text)
        if suffix <= 0:
            raise ValueError("invalid suffix")
        start = max(file_size - suffix, 0)
        end = file_size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else file_size - 1
        end = min(end, file_size - 1)
    if start < 0 or start >= file_size or end < start:
        raise ValueError("range not satisfiable")
    return start, end


def _iter_file(path, start: int, length: int):
    with open(path, "rb") as fp:
        fp.seek(start)
        remaining = length
        while remaining > 0:
            chunk = fp.read(min(MEDIA_CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


@router.get("/clips/{clip_id}/media")
def get_clip_media(clip_id: UUID, request: Request):
    """预览就绪素材的工作副本（支持 HTTP Range，供浏览器 video 播放）。"""
    record = clip_service.get_clip_record(clip_id)
    if record is None:
        raise AppError("clip_not_found", "素材不存在", 404)
    if record["status"] != "ready" or not record["file_path"]:
        raise AppError("clip_not_ready", "素材尚未就绪，无法预览", 409)
    path = storage.resolve(record["file_path"])
    if not path.exists():
        raise AppError("clip_not_ready", "素材文件不存在", 404)

    file_size = path.stat().st_size
    range_header = request.headers.get("range")
    if not range_header:
        return StreamingResponse(
            _iter_file(path, 0, file_size),
            status_code=200,
            media_type="video/mp4",
            headers={
                "Accept-Ranges": "bytes",
                "Content-Length": str(file_size),
            },
        )

    try:
        start, end = _parse_range(range_header, file_size)
    except ValueError:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    length = end - start + 1
    return StreamingResponse(
        _iter_file(path, start, length),
        status_code=206,
        media_type="video/mp4",
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Content-Range": f"bytes {start}-{end}/{file_size}",
        },
    )
