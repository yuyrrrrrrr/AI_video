"""大模型工厂：供应商适配器、主备路由、三层兜底、调用记录（见 spec v1-editing / ticket 05）。"""

from app.core.llmfactory.adapter import (
    ChatResult,
    LLMProviderError,
    OpenAICompatibleAdapter,
    ProviderResponseError,
    TransientProviderError,
)
from app.core.llmfactory.factory import (
    DEFAULT_FALLBACK,
    AttemptTrace,
    ImageInput,
    LLMFactory,
    LLMRequest,
    LLMResult,
    get_llm_factory,
    validate_json_output,
)
from app.core.llmfactory.providers import (
    ProviderConfig,
    Routing,
    get_provider_registry,
    get_routing,
    list_providers_public,
    update_routing,
)

__all__ = [
    "AttemptTrace",
    "ChatResult",
    "DEFAULT_FALLBACK",
    "ImageInput",
    "LLMFactory",
    "LLMProviderError",
    "LLMRequest",
    "LLMResult",
    "OpenAICompatibleAdapter",
    "ProviderConfig",
    "ProviderResponseError",
    "Routing",
    "TransientProviderError",
    "get_llm_factory",
    "get_provider_registry",
    "get_routing",
    "list_providers_public",
    "update_routing",
    "validate_json_output",
]
