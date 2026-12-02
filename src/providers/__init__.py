"""
AYU Universal Multi-Provider LLM Subsystem.

Provides dynamic routing, circuit breaker protection, and unified tool execution
across all major model providers (Gemini, Groq, OpenRouter, OpenAI, DeepSeek, Anthropic, etc.).
"""

from typing import TYPE_CHECKING

from providers.base import (
    BaseLLMProvider,
    NormalizedLLMResponse,
    NormalizedToolCall,
    OpenAICompatibleProvider,
    ProviderHealth,
    read_env_var,
)
from providers.catalog import (
    CATALOG_PROVIDERS,
    get_catalog_provider,
    list_catalog_provider_names,
)
from providers.circuit_breaker import (
    CircuitBreaker,
    ProviderState,
    get_circuit_breaker,
)
from providers.health_monitor import (
    check_all_configured_providers,
    check_provider_health,
)

if TYPE_CHECKING:
    from routers.llm_router import (
        DEFAULT_CASCADE_ORDER,
        ProviderRegistry,
        dispatch_llm_completion,
        get_provider_registry,
    )

__all__ = [
    "BaseLLMProvider",
    "OpenAICompatibleProvider",
    "NormalizedLLMResponse",
    "NormalizedToolCall",
    "ProviderHealth",
    "read_env_var",
    "get_circuit_breaker",
    "CircuitBreaker",
    "ProviderState",
    "check_all_configured_providers",
    "check_provider_health",
    "CATALOG_PROVIDERS",
    "get_catalog_provider",
    "list_catalog_provider_names",
    "dispatch_llm_completion",
    "get_provider_registry",
    "ProviderRegistry",
    "DEFAULT_CASCADE_ORDER",
]


def __getattr__(name: str):
    if name in (
        "dispatch_llm_completion",
        "get_provider_registry",
        "ProviderRegistry",
        "DEFAULT_CASCADE_ORDER",
    ):
        import routers.llm_router as _r
        return getattr(_r, name)
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")

