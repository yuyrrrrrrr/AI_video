from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 仓库根目录（backend/app/config.py -> 上溯两级），用于稳定定位根目录 .env 与相对路径
REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """应用配置：全部来自环境变量 / .env，前缀 AI_VIDEOS_。"""

    model_config = SettingsConfigDict(
        env_prefix="AI_VIDEOS_",
        env_file=(str(REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI-Videos"
    environment: str = "development"
    api_prefix: str = "/api/v1"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://ai_videos:ai_videos@localhost:5444/ai_videos"
    storage_root: Path = Path("storage")

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    # 上传限制
    max_clips_per_project: int = 20
    min_clip_duration_seconds: int = 15
    max_clip_duration_seconds: int = 180
    max_upload_bytes: int = 500 * 1024 * 1024

    # ffmpeg / ffprobe 可执行文件（默认从 PATH 查找；Windows 本地可配置绝对路径）
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    transcode_timeout_seconds: int = 600

    # 肖像打码：YuNet ONNX 人脸检测模型与打码参数
    face_detector_model_path: Path = Path("models/face_detection_yunet_2023mar.onnx")
    face_detector_score_threshold: float = 0.6
    mask_sample_interval: int = 5
    mask_box_expand: float = 1.3
    mask_track_confidence_threshold: float = 0.8
    mask_min_face_coverage: float = 0.2
    mask_mosaic_block: int = 16

    # 后台任务：lease / 心跳 / 视频任务并发（1–2）
    job_lease_seconds: int = 60
    worker_video_concurrency: int = 1
    worker_poll_interval_seconds: float = 1.0

    # 视频分析（本地能力）：ASR / 字幕断句 / 镜头 / 静音 / 关键帧
    asr_backend: str = "funasr"  # funasr（默认）| faster_whisper
    asr_denoise_filter: str = "afftdn"  # ffmpeg 音频降噪滤镜；可切换 arnndn
    asr_hotwords: str = "艾灸,拔罐,推拿,刮痧,中药,调理,湿气,气血"
    subtitle_max_chars: int = 16
    subtitle_min_duration_seconds: float = 0.8
    subtitle_max_duration_seconds: float = 6.0
    subtitle_pause_break_seconds: float = 0.3
    subtitle_min_fragment_seconds: float = 0.2
    shot_detection_threshold: float = 27.0
    silence_min_duration_seconds: float = 0.3
    silence_adaptive_ratio: float = 0.35
    keyframe_max_count: int = 12
    keyframe_max_long_edge: int = 512
    keyframe_jpeg_quality: int = 80

    # 合规审查：可编辑的种子违禁词库文件（禁止类 / 提示类）
    compliance_lexicon_path: Path = Path("backend/app/resources/compliance_lexicon.json")

    # 成片导出渲染：ASS 字幕字体（容器镜像使用 Noto Sans CJK；Windows 本地可用 Microsoft YaHei）
    export_font_name: str = "Noto Sans CJK SC"
    export_fonts_dir: str = ""
    export_ffmpeg_path: str = ""  # 留空时优先用 imageio-ffmpeg 自带的 libass 版 ffmpeg

    # 点子王：默认一次产出选题数
    ideation_default_count: int = 5

    # 大模型工厂：通义千问（主力）→ 豆包（备选）
    llm_primary_provider: str = "qwen"
    llm_backup_provider: str = "doubao"
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_retry_base_delay_seconds: float = 0.5

    # 模型供应商配置（按官方 OpenAI 兼容接口；密钥需通过环境变量注入）
    qwen_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    qwen_api_key: str = ""
    qwen_model: str = "qwen3-vl-plus"

    doubao_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    doubao_api_key: str = ""
    doubao_model: str = "doubao-seed-2-2-turbo-261215"

    @field_validator("storage_root")
    @classmethod
    def _resolve_storage_root(cls, value: Path) -> Path:
        """相对路径一律按仓库根目录解析，避免因启动时工作目录不同导致路径漂移。"""
        return value if value.is_absolute() else (REPO_ROOT / value).resolve()

    @field_validator("face_detector_model_path")
    @classmethod
    def _resolve_model_path(cls, value: Path) -> Path:
        return value if value.is_absolute() else (REPO_ROOT / value).resolve()

    @field_validator("compliance_lexicon_path")
    @classmethod
    def _resolve_lexicon_path(cls, value: Path) -> Path:
        return value if value.is_absolute() else (REPO_ROOT / value).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
