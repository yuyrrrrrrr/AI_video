"""模型供应商注册表与主备路由（llm_routing 单行表，切换后热生效）。"""

from dataclasses import dataclass
from datetime import datetime

from app.config import get_settings
from app.core.exceptions import AppError
from app.db.connection import open_connection


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    display_name: str
    base_url: str
    api_key: str
    model: str


@dataclass(frozen=True)
class Routing:
    primary_provider: str
    backup_provider: str
    updated_at: datetime | None = None


def get_provider_registry() -> dict[str, ProviderConfig]:
    """应用层模型注册表：按 settings 构造当前可用的供应商（密钥只留在服务端）。"""
    settings = get_settings()
    return {
        "qwen": ProviderConfig(
            name="qwen",
            display_name="通义千问 VL",
            base_url=settings.qwen_base_url,
            api_key=settings.qwen_api_key,
            model=settings.qwen_model,
        ),
        "doubao": ProviderConfig(
            name="doubao",
            display_name="豆包视觉大模型",
            base_url=settings.doubao_base_url,
            api_key=settings.doubao_api_key,
            model=settings.doubao_model,
        ),
    }


def list_providers_public() -> list[dict]:
    """供应商列表（公开信息，不包含 API key 明文）。"""
    return [
        {
            "name": provider.name,
            "display_name": provider.display_name,
            "model": provider.model,
            "base_url": provider.base_url,
            "configured": bool(provider.api_key),
        }
        for provider in get_provider_registry().values()
    ]


def get_routing() -> Routing:
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT primary_provider, backup_provider, updated_at FROM llm_routing WHERE id = 1"
        )
        row = cur.fetchone()
    if row is not None:
        return Routing(row["primary_provider"], row["backup_provider"], row["updated_at"])
    settings = get_settings()
    return Routing(settings.llm_primary_provider, settings.llm_backup_provider, None)


def update_routing(primary_provider: str, backup_provider: str) -> Routing:
    """校验供应商属于注册表且主备不同，持久化后立即生效（工厂每次调用实时读取路由）。"""
    registry = get_provider_registry()
    for name in (primary_provider, backup_provider):
        if name not in registry:
            raise AppError("invalid_llm_provider", f"未知的模型供应商：{name}", 400)
    if primary_provider == backup_provider:
        raise AppError("invalid_llm_routing", "主力模型与备份模型不能相同", 400)
    with open_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO llm_routing (id, primary_provider, backup_provider, updated_at)
            VALUES (1, %s, %s, now())
            ON CONFLICT (id) DO UPDATE
            SET primary_provider = EXCLUDED.primary_provider,
                backup_provider = EXCLUDED.backup_provider,
                updated_at = now()
            RETURNING primary_provider, backup_provider, updated_at
            """,
            (primary_provider, backup_provider),
        )
        row = cur.fetchone()
    return Routing(row["primary_provider"], row["backup_provider"], row["updated_at"])
