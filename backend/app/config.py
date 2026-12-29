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

    # 大模型工厂：通义千问（主力）→ 豆包（备选）
    llm_primary_provider: str = "qwen"
    llm_backup_provider: str = "doubao"
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
