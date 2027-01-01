"""独立后台任务执行器（ticket 03）：领取 transcode / mask 任务并执行。

任务框架（app/service/tasks.py）：pending / running / succeeded / failed、进度、错误、
SKIP LOCKED 领取、lease / heartbeat 过期重领、dedupe_key 幂等去重、priority 优先级。

运行方式：
- python -m app.worker           持续轮询（并发数由 AI_VIDEOS_WORKER_VIDEO_CONCURRENCY 控制，1–2）
- python -m app.worker --once    跑完当前 pending 任务后退出
"""

import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor

from app.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.service import clips as clip_service
from app.service import storage
from app.service import tasks
from app.service.face_detection import FaceDetector, get_face_detector
from app.service.masking import mask_video
from app.service.media import probe_media, transcode_to_working_copy

logger = get_logger(__name__)


class Worker:
    """任务执行器：按 kinds 领取任务并分发给对应 handler。"""

    def __init__(
        self,
        *,
        detector: FaceDetector | None = None,
        asr_adapter=None,
        llm_factory=None,
        kinds: tuple[str, ...] = ("transcode", "mask", "analyze", "generate_drafts", "export", "batch_export"),
    ) -> None:
        self._detector = detector
        self.asr_adapter = asr_adapter
        self.llm_factory = llm_factory
        self.kinds = list(kinds)
        self.lease_seconds = get_settings().job_lease_seconds

    def get_detector(self) -> FaceDetector:
        if self._detector is None:
            self._detector = get_face_detector()
        return self._detector

    def run_once(self) -> bool:
        job = tasks.claim_next_job(kinds=self.kinds, lease_seconds=self.lease_seconds)
        if job is None:
            return False
        self.execute(job)
        return True

    def execute(self, job: dict) -> None:
        job_id = str(job["id"])
        handler = _HANDLERS.get(job["kind"])
        if handler is None:
            tasks.finish_job(job_id, "failed", error_message=f"未知任务类型：{job['kind']}")
            return
        try:
            with tasks.JobHeartbeat(job_id, self.lease_seconds):
                handler(job, self)
        except Exception as exc:  # handler 自身异常时兜底把任务标 failed
            message = str(exc) or type(exc).__name__
            tasks.finish_job(job_id, "failed", error_message=message[:1000])
            logger.exception("job failed unexpectedly", extra={"job_id": job_id, "kind": job["kind"]})

    def run_forever(self, *, once: bool = False) -> None:
        while True:
            if not self.run_once():
                if once:
                    break
                time.sleep(get_settings().worker_poll_interval_seconds)


def _handle_transcode(job: dict, worker: Worker) -> None:
    job_id = str(job["id"])
    clip_id = (job.get("payload") or {}).get("clip_id")
    record = clip_service.get_clip_record(clip_id) if clip_id else None
    if record is None:
        tasks.finish_job(job_id, "failed", error_message="素材不存在")
        return

    clip_service.mark_clip_processing(clip_id)
    try:
        source = storage.resolve(record["original_path"])
        if not source.exists():
            raise RuntimeError(f"原始文件不存在：{record['original_path']}")
        info = probe_media(source)
        working_rel = storage.working_rel_path(record["project_id"], clip_id)
        working_abs = storage.resolve(working_rel)
        transcode_to_working_copy(source, working_abs, has_audio=info.has_audio)
        tasks.update_job_progress(job_id, 80)

        if record["needs_masking"]:
            # 需要打码：转码完成后保持 processing，入队打码任务
            clip_service.mark_clip_transcoded(
                clip_id,
                file_path=working_rel,
                duration_seconds=info.duration_seconds,
                width=info.width,
                height=info.height,
                rotation_degrees=info.rotation_degrees,
            )
            tasks.enqueue_job(
                kind="mask",
                payload={"clip_id": str(clip_id)},
                project_id=str(record["project_id"]),
                dedupe_key=f"mask:{clip_id}",
            )
        else:
            clip_service.mark_clip_ready(
                clip_id,
                file_path=working_rel,
                duration_seconds=info.duration_seconds,
                width=info.width,
                height=info.height,
                rotation_degrees=info.rotation_degrees,
            )
            tasks.enqueue_job(
                kind="analyze",
                payload={"clip_id": str(clip_id)},
                project_id=str(record["project_id"]),
                dedupe_key=f"analyze:{clip_id}",
            )
        tasks.finish_job(job_id, "succeeded")
        logger.info(
            "transcode job succeeded",
            extra={"job_id": job_id, "clip_id": str(clip_id)},
        )
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        clip_service.mark_clip_failed(clip_id, f"转码失败：{message}")
        tasks.finish_job(job_id, "failed", error_message=message)
        logger.exception(
            "transcode job failed",
            extra={"job_id": job_id, "clip_id": str(clip_id)},
        )


def _handle_mask(job: dict, worker: Worker) -> None:
    job_id = str(job["id"])
    clip_id = (job.get("payload") or {}).get("clip_id")
    record = clip_service.get_clip_record(clip_id) if clip_id else None
    if record is None:
        tasks.finish_job(job_id, "failed", error_message="素材不存在")
        return

    temp_abs = None
    try:
        if not record["file_path"]:
            raise RuntimeError("素材尚无工作副本")
        working_abs = storage.resolve(record["file_path"])
        if not working_abs.exists():
            raise RuntimeError("工作副本不存在")
        temp_abs = working_abs.parent / "masked.tmp.mp4"
        detector = worker.get_detector()

        last_reported = [-1]

        def report_progress(pct: int) -> None:
            if pct >= 100 or pct >= last_reported[0] + 5:
                tasks.update_job_progress(job_id, pct)
                last_reported[0] = pct

        result = mask_video(
            working_abs,
            temp_abs,
            detector=detector,
            width=int(record["width"]),
            height=int(record["height"]),
            progress_cb=report_progress,
        )
        os.replace(temp_abs, working_abs)

        # 打码成功后删除导入临时目录中的未打码原件
        if record["original_path"]:
            original_abs = storage.resolve(record["original_path"])
            storage.remove_path(original_abs)
            try:
                original_abs.parent.rmdir()
            except OSError:
                pass

        clip_service.mark_clip_masked(clip_id)
        tasks.enqueue_job(
            kind="analyze",
            payload={"clip_id": str(clip_id)},
            project_id=str(record["project_id"]),
            dedupe_key=f"analyze:{clip_id}",
        )
        tasks.finish_job(
            job_id,
            "succeeded",
            result={
                "frames": result.frames,
                "coverage": round(result.coverage, 3),
                "used_fallback": result.used_fallback,
            },
        )
        logger.info(
            "mask job succeeded",
            extra={
                "job_id": job_id,
                "clip_id": str(clip_id),
                "coverage": round(result.coverage, 3),
                "used_fallback": result.used_fallback,
            },
        )
    except Exception as exc:
        if temp_abs is not None:
            storage.remove_path(temp_abs)
        message = str(exc) or type(exc).__name__
        clip_service.mark_clip_failed(clip_id, f"打码失败：{message}")
        tasks.finish_job(job_id, "failed", error_message=message)
        logger.exception(
            "mask job failed",
            extra={"job_id": job_id, "clip_id": str(clip_id)},
        )


def _handle_analyze(job: dict, worker: Worker) -> None:
    """视频分析 agent：一次 graph run 对应一条 ready 素材。"""
    from app.agents.analysis.graph import run_analysis_agent

    job_id = str(job["id"])
    clip_id = (job.get("payload") or {}).get("clip_id")
    record = clip_service.get_clip_record(clip_id) if clip_id else None
    if record is None:
        tasks.finish_job(job_id, "failed", error_message="素材不存在")
        return

    clip_service.mark_analysis_status(clip_id, "running")
    try:
        state = run_analysis_agent(
            clip_id,
            asr_adapter=worker.asr_adapter,
            llm_factory=worker.llm_factory,
        )
        tasks.finish_job(
            job_id,
            "succeeded",
            result={
                "clip_id": str(clip_id),
                "highlights": len(state.get("highlights", [])),
                "highlight_source": state.get("highlight_source"),
                "category": state.get("content_category"),
                "category_source": state.get("content_category_source"),
                "degraded": bool(state.get("degraded")),
            },
        )
        logger.info(
            "analyze job succeeded",
            extra={
                "job_id": job_id,
                "clip_id": str(clip_id),
                "highlight_source": state.get("highlight_source"),
                "category_source": state.get("content_category_source"),
            },
        )
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        clip_service.mark_analysis_status(clip_id, "failed")
        tasks.finish_job(job_id, "failed", error_message=message)
        logger.exception(
            "analyze job failed",
            extra={"job_id": job_id, "clip_id": str(clip_id)},
        )


def _handle_generate_drafts(job: dict, worker: Worker) -> None:
    """编导 agent：一次 generate_drafts job 跑 load_context → script → arrange → save。"""
    from app.agents.director.graph import run_director_agent

    job_id = str(job["id"])
    payload = job.get("payload") or {}
    project_id = payload.get("project_id")
    try:
        state = run_director_agent(
            project_id,
            target_duration_seconds=int(payload.get("target_duration_seconds", 30)),
            candidate_count=int(payload.get("candidate_count", 3)),
            topic_id=payload.get("topic_id"),
            llm_factory=worker.llm_factory,
        )
        drafts = state.get("drafts", [])
        tasks.finish_job(
            job_id,
            "succeeded",
            result={
                "draft_ids": [str(draft["id"]) for draft in drafts],
                "draft_count": len(drafts),
                "warning": state.get("warning"),
                "script_id": state.get("script_id"),
                "degraded": bool(state.get("degraded")),
            },
        )
        logger.info(
            "generate_drafts job succeeded",
            extra={"job_id": job_id, "project_id": str(project_id), "draft_count": len(drafts)},
        )
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        tasks.finish_job(job_id, "failed", error_message=message)
        logger.exception(
            "generate_drafts job failed",
            extra={"job_id": job_id, "project_id": str(project_id)},
        )


def _handle_export(job: dict, worker: Worker) -> None:
    """单条成片导出：ffmpeg 渲染（9:16、ASS 字幕、科普提示语）并更新导出进度 / 状态。"""
    from app.service import exports as export_service
    from app.service.export_render import render_export

    job_id = str(job["id"])
    payload = job.get("payload") or {}
    export_id = payload.get("export_id")
    draft_id = payload.get("draft_id")
    try:
        export_service.get_export(export_id)
    except Exception as exc:
        tasks.finish_job(job_id, "failed", error_message=str(exc))
        return

    export_service.mark_export_running(export_id)

    def report(percent: int) -> None:
        tasks.update_job_progress(job_id, percent)
        export_service.update_export_progress(export_id, percent)

    try:
        output_rel = f"exports/{export_id}/final.mp4"
        output_abs = storage.resolve(output_rel)
        render_export(draft_id, output_abs, progress_cb=report)
        export_service.mark_export_succeeded(export_id, output_rel)
        tasks.finish_job(
            job_id, "succeeded", result={"export_id": str(export_id), "output_path": output_rel}
        )
        logger.info(
            "export job succeeded",
            extra={"job_id": job_id, "export_id": str(export_id), "draft_id": str(draft_id)},
        )
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        export_service.mark_export_failed(export_id, message)
        tasks.finish_job(job_id, "failed", error_message=message)
        logger.exception(
            "export job failed",
            extra={"job_id": job_id, "export_id": str(export_id), "draft_id": str(draft_id)},
        )


def _handle_batch_export(job: dict, worker: Worker) -> None:
    """批量导出：逐条渲染未成功的成片，成功后打包 zip；部分失败生成失败报告并可重试。"""
    from app.service import export_batches as batch_service
    from app.service import exports as export_service
    from app.service.export_render import render_export

    job_id = str(job["id"])
    payload = job.get("payload") or {}
    batch_id = payload.get("batch_id")
    try:
        batch = batch_service.get_batch(batch_id)
    except Exception as exc:
        tasks.finish_job(job_id, "failed", error_message=str(exc))
        return

    batch_service.mark_batch_running(batch_id)
    items = batch["items"]
    total = max(len(items), 1)

    for index, item in enumerate(items):
        if item["status"] == "succeeded":
            continue
        export_id = item["id"]
        draft_id = item["draft_id"]
        export_service.mark_export_running(export_id)

        def report(percent: int, index: int = index, export_id: str = export_id) -> None:
            export_service.update_export_progress(export_id, percent)
            overall = int(((index + percent / 100.0) / total) * 100)
            tasks.update_job_progress(job_id, min(overall, 99))

        try:
            output_rel = f"exports/{export_id}/final.mp4"
            render_export(draft_id, storage.resolve(output_rel), progress_cb=report)
            export_service.mark_export_succeeded(export_id, output_rel)
        except Exception as exc:
            export_service.mark_export_failed(export_id, str(exc) or type(exc).__name__)

    final = batch_service.get_batch(batch_id)
    succeeded = [item for item in final["items"] if item["status"] == "succeeded"]
    failed = [item for item in final["items"] if item["status"] == "failed"]
    zip_rel = batch_service.build_zip(batch_id, succeeded) if succeeded else None

    if failed:
        error_message = (
            f"{len(failed)} 条导出失败，{len(succeeded)} 条成功"
            if succeeded
            else f"{len(failed)} 条导出失败"
        )
        batch_service.mark_batch_finished(
            batch_id, "failed", zip_path=zip_rel, error_message=error_message
        )
        tasks.finish_job(job_id, "failed", error_message=error_message)
        logger.warning(
            "batch export finished with failures",
            extra={"job_id": job_id, "batch_id": str(batch_id), "failed": len(failed)},
        )
    else:
        batch_service.mark_batch_finished(batch_id, "succeeded", zip_path=zip_rel)
        tasks.finish_job(
            job_id,
            "succeeded",
            result={"batch_id": str(batch_id), "zip_path": zip_rel, "export_count": len(succeeded)},
        )
        logger.info(
            "batch export succeeded",
            extra={"job_id": job_id, "batch_id": str(batch_id), "export_count": len(succeeded)},
        )


_HANDLERS = {
    "transcode": _handle_transcode,
    "mask": _handle_mask,
    "analyze": _handle_analyze,
    "generate_drafts": _handle_generate_drafts,
    "export": _handle_export,
    "batch_export": _handle_batch_export,
}


def run_pending_jobs_once(
    *,
    detector: FaceDetector | None = None,
    kinds: list[str] | tuple[str, ...] | None = None,
    asr_adapter=None,
    llm_factory=None,
) -> bool:
    """领取并执行一个 pending 任务；没有任务时返回 False。"""
    worker = Worker(
        detector=detector,
        asr_adapter=asr_adapter,
        llm_factory=llm_factory,
        kinds=tuple(kinds)
        if kinds is not None
        else ("transcode", "mask", "analyze", "generate_drafts", "export", "batch_export"),
    )
    return worker.run_once()


def main() -> None:
    parser = argparse.ArgumentParser(description="AI-Videos 后台任务执行器（transcode / mask）")
    parser.add_argument("--once", action="store_true", help="跑完当前 pending 任务后退出")
    args = parser.parse_args()
    settings = get_settings()
    configure_logging(settings.log_level)

    if args.once:
        Worker().run_forever(once=True)
        return

    concurrency = max(1, min(2, settings.worker_video_concurrency))
    workers = [Worker() for _ in range(concurrency)]
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(worker.run_forever) for worker in workers]
        try:
            for future in futures:
                future.result()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
