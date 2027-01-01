"""原始素材应用服务：上传 / 状态 / 打码标注 / 转码任务 / 删除（ticket 02）。"""

import shutil
import uuid
from pathlib import Path

from fastapi import UploadFile
from psycopg.types.json import Jsonb

from app.config import get_settings
from app.core.exceptions import AppError
from app.db.connection import open_connection
from app.service import projects as project_service
from app.service import storage
from app.service.media import MediaProbeError, probe_media

ALLOWED_EXTENSIONS = {".mp4", ".mov"}
UPLOAD_CHUNK_SIZE = 1024 * 1024

CLIP_COLUMNS = (
    "id, project_id, original_filename, needs_masking, status, failure_reason, "
    "duration_seconds, width, height, rotation_degrees, analysis_status, "
    "content_category, content_category_source, created_at, updated_at"
)
RECORD_COLUMNS = f"{CLIP_COLUMNS}, file_path, original_path"


def list_clips_for_project(project_id) -> list[dict]:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {CLIP_COLUMNS} FROM source_clips WHERE project_id = %s "
            "ORDER BY created_at, id",
            (str(project_id),),
        )
        return cur.fetchall()


def get_clip(clip_id) -> dict:
    record = get_clip_record(clip_id)
    if record is None:
        raise AppError("clip_not_found", "素材不存在", 404)
    return record


def get_clip_record(clip_id) -> dict | None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {RECORD_COLUMNS} FROM source_clips WHERE id = %s", (str(clip_id),))
        return cur.fetchone()


def _normalize_masking_flags(count: int, needs_masking: list[bool] | None) -> list[bool]:
    if needs_masking is None or len(needs_masking) == 0:
        return [True] * count
    if len(needs_masking) != count:
        raise AppError(
            "validation_error",
            "needs_masking 数量必须与上传文件数量一致",
            422,
        )
    return [bool(flag) for flag in needs_masking]


async def _stream_to_import_tmp(
    upload: UploadFile, target: Path, *, max_bytes: int, filename: str
) -> int:
    storage.ensure_parent(target)
    total = 0
    try:
        with target.open("wb") as fp:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    if max_bytes >= 1024 * 1024:
                        limit_text = f"{max_bytes // (1024 * 1024)}MB"
                    else:
                        limit_text = f"{max_bytes} 字节"
                    raise AppError(
                        "file_too_large",
                        f"素材 {filename} 超过大小限制（最大 {limit_text}）",
                        413,
                    )
                fp.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        _remove_empty_dir(target.parent)
        raise
    if total == 0:
        target.unlink(missing_ok=True)
        _remove_empty_dir(target.parent)
        raise AppError("invalid_media", f"视频文件为空：{filename}", 400)
    return total


def _remove_empty_dir(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass


async def upload_clips(
    project_id, files: list[UploadFile], needs_masking: list[bool] | None
) -> list[dict]:
    """批量上传原始素材：全部校验通过才落库（原子），落库后为每条素材排一个 transcode 任务。"""
    settings = get_settings()
    project_service.require_project(project_id)

    if not files:
        raise AppError("validation_error", "请至少上传一个视频文件", 422)
    flags = _normalize_masking_flags(len(files), needs_masking)

    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) AS n FROM source_clips WHERE project_id = %s",
            (str(project_id),),
        )
        existing = cur.fetchone()["n"]
    max_clips = settings.max_clips_per_project
    if existing + len(files) > max_clips:
        raise AppError(
            "clip_limit_exceeded",
            f"单个项目最多上传 {max_clips} 条素材，当前已有 {existing} 条，本次上传 {len(files)} 条",
            400,
        )

    staged: list[dict] = []
    created_paths: list[Path] = []
    try:
        for upload, flag in zip(files, flags):
            filename = upload.filename or ""
            suffix = Path(filename).suffix.lower()
            if suffix not in ALLOWED_EXTENSIONS:
                raise AppError(
                    "unsupported_format",
                    f"不支持的视频格式：{filename or '未命名文件'}（仅支持 mp4 / mov）",
                    400,
                )
            clip_id = uuid.uuid4()
            tmp_rel = storage.import_tmp_rel_path(clip_id, filename)
            tmp_abs = storage.resolve(tmp_rel)
            await _stream_to_import_tmp(
                upload, tmp_abs, max_bytes=settings.max_upload_bytes, filename=filename
            )
            created_paths.append(tmp_abs)
            try:
                info = probe_media(tmp_abs)
            except MediaProbeError as exc:
                raise AppError(
                    "invalid_media", f"无法解析视频文件：{filename}（{exc}）", 400
                ) from exc
            if not (
                settings.min_clip_duration_seconds
                <= info.duration_seconds
                <= settings.max_clip_duration_seconds
            ):
                raise AppError(
                    "clip_duration_out_of_range",
                    f"素材 {filename} 时长 {info.duration_seconds:.1f} 秒，"
                    f"需在 {settings.min_clip_duration_seconds}–"
                    f"{settings.max_clip_duration_seconds} 秒之间",
                    400,
                )
            staged.append(
                {
                    "clip_id": clip_id,
                    "filename": filename,
                    "needs_masking": flag,
                    "tmp_rel": tmp_rel,
                    "tmp_abs": tmp_abs,
                    "info": info,
                }
            )

        # 全部校验通过后再归档文件并落库
        for item in staged:
            if item["needs_masking"]:
                original_rel = item["tmp_rel"]
            else:
                original_rel = storage.archive_original_rel_path(
                    project_id, item["clip_id"], item["filename"]
                )
                archive_abs = storage.resolve(original_rel)
                storage.ensure_parent(archive_abs)
                shutil.move(str(item["tmp_abs"]), str(archive_abs))
                created_paths.append(archive_abs)
            item["original_rel"] = original_rel

        result: list[dict] = []
        with open_connection() as conn, conn.cursor() as cur:
            for item in staged:
                info = item["info"]
                cur.execute(
                    f"""
                    INSERT INTO source_clips (
                        id, project_id, original_filename, original_path,
                        duration_seconds, width, height, rotation_degrees,
                        needs_masking, status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'uploaded')
                    RETURNING {CLIP_COLUMNS}
                    """,
                    (
                        str(item["clip_id"]),
                        str(project_id),
                        item["filename"],
                        item["original_rel"],
                        info.duration_seconds,
                        info.width,
                        info.height,
                        info.rotation_degrees,
                        item["needs_masking"],
                    ),
                )
                result.append(cur.fetchone())
                cur.execute(
                    """
                    INSERT INTO jobs (project_id, kind, status, priority, dedupe_key, payload)
                    VALUES (%s, 'transcode', 'pending', 0, %s, %s)
                    """,
                    (
                        str(project_id),
                        f"transcode:{item['clip_id']}",
                        Jsonb({"clip_id": str(item["clip_id"])}),
                    ),
                )
        return result
    except Exception:
        for path in created_paths:
            storage.remove_path(path)
            _remove_empty_dir(path.parent)
        for item in staged:
            _remove_empty_dir(storage.storage_root() / storage.import_tmp_rel_dir(item["clip_id"]))
        raise


def update_clip_masking(clip_id, needs_masking: bool) -> dict:
    """在处理开始前修改打码标注：在导入临时目录与项目归档目录之间移动原件。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {RECORD_COLUMNS} FROM source_clips WHERE id = %s FOR UPDATE",
            (str(clip_id),),
        )
        record = cur.fetchone()
        if record is None:
            raise AppError("clip_not_found", "素材不存在", 404)
        if record["status"] != "uploaded":
            raise AppError("clip_not_modifiable", "素材处理已开始，无法修改打码标注", 409)

        old_abs = storage.resolve(record["original_path"])
        if needs_masking:
            new_rel = storage.import_tmp_rel_path(clip_id, record["original_filename"])
        else:
            new_rel = storage.archive_original_rel_path(
                record["project_id"], clip_id, record["original_filename"]
            )
        new_abs = storage.resolve(new_rel)
        if old_abs != new_abs:
            storage.ensure_parent(new_abs)
            if old_abs.exists():
                shutil.move(str(old_abs), str(new_abs))
            _remove_empty_dir(old_abs.parent)

        cur.execute(
            "UPDATE source_clips SET needs_masking = %s, original_path = %s, updated_at = now() "
            "WHERE id = %s",
            (needs_masking, new_rel, str(clip_id)),
        )
        cur.execute(f"SELECT {CLIP_COLUMNS} FROM source_clips WHERE id = %s", (str(clip_id),))
        return cur.fetchone()


def delete_clip(clip_id) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {RECORD_COLUMNS} FROM source_clips WHERE id = %s FOR UPDATE",
            (str(clip_id),),
        )
        record = cur.fetchone()
        if record is None:
            raise AppError("clip_not_found", "素材不存在", 404)
        cur.execute(
            "SELECT count(*) AS n FROM draft_segments WHERE clip_id = %s", (str(clip_id),)
        )
        if cur.fetchone()["n"] > 0:
            raise AppError(
                "clip_referenced_by_draft", "该素材已被草稿引用，请先删除相关草稿", 409
            )
        cur.execute(
            "DELETE FROM jobs WHERE status IN ('pending', 'running') "
            "AND payload->>'clip_id' = %s",
            (str(clip_id),),
        )
        cur.execute("DELETE FROM source_clips WHERE id = %s", (str(clip_id),))

    storage.remove_path(storage.clip_dir(record["project_id"], clip_id))
    storage.remove_path(storage.storage_root() / storage.import_tmp_rel_dir(clip_id))


def retry_clip(clip_id) -> dict:
    """失败可重试：转码失败重新排 transcode；转码已完成但打码失败则只重排 mask。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {RECORD_COLUMNS} FROM source_clips WHERE id = %s FOR UPDATE",
            (str(clip_id),),
        )
        record = cur.fetchone()
        if record is None:
            raise AppError("clip_not_found", "素材不存在", 404)
        if record["status"] != "failed":
            raise AppError("clip_not_failed", "只有处理失败的素材可以重试", 409)

        if record["needs_masking"] and record["file_path"]:
            new_status, job_kind, dedupe_key = "processing", "mask", f"mask:{clip_id}"
        else:
            new_status, job_kind, dedupe_key = "uploaded", "transcode", f"transcode:{clip_id}"

        cur.execute(
            f"UPDATE source_clips SET status = %s, failure_reason = NULL, updated_at = now() "
            f"WHERE id = %s RETURNING {CLIP_COLUMNS}",
            (new_status, str(clip_id)),
        )
        clip = cur.fetchone()
        cur.execute(
            """
            INSERT INTO jobs (project_id, kind, status, priority, dedupe_key, payload)
            VALUES (%s, %s, 'pending', 0, %s, %s)
            """,
            (
                str(record["project_id"]),
                job_kind,
                dedupe_key,
                Jsonb({"clip_id": str(clip_id)}),
            ),
        )
        return clip


def mark_clip_processing(clip_id) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE source_clips SET status = 'processing', updated_at = now() WHERE id = %s",
            (str(clip_id),),
        )


def mark_clip_transcoded(
    clip_id,
    *,
    file_path: str,
    duration_seconds: float,
    width: int,
    height: int,
    rotation_degrees: int,
) -> None:
    """转码完成：记录工作副本与元数据；需要打码的素材保持 processing，等待 mask 任务。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE source_clips
            SET status = 'processing', failure_reason = NULL, file_path = %s,
                duration_seconds = %s, width = %s, height = %s,
                rotation_degrees = %s, updated_at = now()
            WHERE id = %s
            """,
            (
                file_path,
                duration_seconds,
                width,
                height,
                rotation_degrees,
                str(clip_id),
            ),
        )


def mark_clip_masked(clip_id) -> None:
    """打码成功：工作副本已是打码版，未打码原件已删除（original_path 置空）。"""
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE source_clips
            SET status = 'ready', failure_reason = NULL, original_path = NULL, updated_at = now()
            WHERE id = %s
            """,
            (str(clip_id),),
        )


def mark_clip_ready(
    clip_id,
    *,
    file_path: str,
    duration_seconds: float,
    width: int,
    height: int,
    rotation_degrees: int,
) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE source_clips
            SET status = 'ready', failure_reason = NULL, file_path = %s,
                duration_seconds = %s, width = %s, height = %s,
                rotation_degrees = %s, updated_at = now()
            WHERE id = %s
            """,
            (
                file_path,
                duration_seconds,
                width,
                height,
                rotation_degrees,
                str(clip_id),
            ),
        )


def mark_clip_failed(clip_id, reason: str) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE source_clips SET status = 'failed', failure_reason = %s, updated_at = now() "
            "WHERE id = %s",
            (reason[:1000], str(clip_id)),
        )


CONTENT_CATEGORIES = ("知识科普", "店面宣传", "日常活动展示", "顾客体验")


def mark_analysis_status(clip_id, status: str) -> None:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE source_clips SET analysis_status = %s, updated_at = now() WHERE id = %s",
            (status, str(clip_id)),
        )


def request_analysis(clip_id) -> dict:
    """手动重新触发分析 / 分析失败重试：仅 ready 且当前不在分析中的素材可触发。"""
    from app.service import tasks

    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {RECORD_COLUMNS} FROM source_clips WHERE id = %s FOR UPDATE",
            (str(clip_id),),
        )
        record = cur.fetchone()
        if record is None:
            raise AppError("clip_not_found", "素材不存在", 404)
        if record["status"] != "ready":
            raise AppError("clip_not_ready", "素材尚未就绪，无法分析", 409)
        if record["analysis_status"] in ("pending", "running"):
            raise AppError("analysis_in_progress", "素材分析进行中，请稍后再试", 409)
        cur.execute(
            f"UPDATE source_clips SET analysis_status = 'pending', updated_at = now() "
            f"WHERE id = %s RETURNING {CLIP_COLUMNS}",
            (str(clip_id),),
        )
        clip = cur.fetchone()

    tasks.enqueue_job(
        kind="analyze",
        payload={"clip_id": str(clip_id)},
        project_id=str(record["project_id"]),
        dedupe_key=f"analyze:{clip_id}",
    )
    return clip


def update_clip_category(clip_id, category: str) -> dict:
    """手动修改内容分类：来源变为 manual。"""
    category = (category or "").strip()
    if category not in CONTENT_CATEGORIES:
        raise AppError(
            "invalid_category",
            "内容分类必须是：知识科普 / 店面宣传 / 日常活动展示 / 顾客体验",
            400,
        )
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE source_clips SET content_category = %s, content_category_source = 'manual', "
            f"updated_at = now() WHERE id = %s RETURNING {CLIP_COLUMNS}",
            (category, str(clip_id)),
        )
        row = cur.fetchone()
    if row is None:
        raise AppError("clip_not_found", "素材不存在", 404)
    return row


def get_clip_analysis(clip_id) -> dict:
    """素材分析结果视图：转写字幕、镜头、静音、高光与内容分类（含降级标记）。"""
    record = get_clip_record(clip_id)
    if record is None:
        raise AppError("clip_not_found", "素材不存在", 404)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT line_index, start_seconds, end_seconds, text FROM transcript_lines "
            "WHERE clip_id = %s ORDER BY line_index",
            (str(clip_id),),
        )
        transcript_lines = cur.fetchall()
        cur.execute(
            "SELECT shot_index, start_seconds, end_seconds FROM clip_shots "
            "WHERE clip_id = %s ORDER BY shot_index",
            (str(clip_id),),
        )
        shots = cur.fetchall()
        cur.execute(
            "SELECT start_seconds, end_seconds FROM clip_silences "
            "WHERE clip_id = %s ORDER BY start_seconds",
            (str(clip_id),),
        )
        silences = cur.fetchall()
        cur.execute(
            "SELECT start_seconds, end_seconds, score, reason, source FROM clip_highlights "
            "WHERE clip_id = %s ORDER BY score DESC, start_seconds",
            (str(clip_id),),
        )
        highlights = cur.fetchall()

    def _numbers(row: dict) -> dict:
        for key in ("start_seconds", "end_seconds", "score"):
            if key in row and row[key] is not None:
                row[key] = float(row[key])
        return row

    transcript_lines = [_numbers(dict(row)) for row in transcript_lines]
    shots = [_numbers(dict(row)) for row in shots]
    silences = [_numbers(dict(row)) for row in silences]
    highlights = [_numbers(dict(row)) for row in highlights]
    degraded = record["content_category_source"] == "fallback" or any(
        item["source"] == "heuristic" for item in highlights
    )
    return {
        "clip_id": str(clip_id),
        "analysis_status": record["analysis_status"],
        "content_category": record["content_category"],
        "content_category_source": record["content_category_source"],
        "degraded": degraded,
        "transcript_lines": transcript_lines,
        "shots": shots,
        "silences": silences,
        "highlights": highlights,
    }
