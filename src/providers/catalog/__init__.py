"""
Catalog of Major LLM Providers.

Exposes standard provider implementations and dynamic lookup registry.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Type

from providers.base import BaseLLMProvider
from providers.catalog.anthropic import AnthropicProvider
from providers.catalog.cloudflare import CloudflareProvider
from providers.catalog.cohere import CohereProvider
from providers.catalog.deepseek import DeepSeekProvider
from providers.catalog.edenai import EdenAIProvider
from providers.catalog.gemini import GeminiProvider
from providers.catalog.groq import GroqProvider
from providers.catalog.mistral import MistralProvider
from providers.catalog.ollama import OllamaProvider
from providers.catalog.openai import OpenAIProvider
from providers.catalog.openrouter import OpenRouterProvider
from providers.catalog.perplexity import PerplexityProvider
from providers.catalog.subq import SubQProvider
from providers.catalog.together import TogetherProvider
from providers.catalog.vercel import VercelProvider
from providers.catalog.xai import XAIProvider

CATALOG_PROVIDERS: dict[str, type[BaseLLMProvider]] = {
    "subq": SubQProvider,
    "gemini": GeminiProvider,
    "cloudflare": CloudflareProvider,
    "groq": GroqProvider,
    "openrouter": OpenRouterProvider,
    "openai": OpenAIProvider,
    "deepseek": DeepSeekProvider,
    "edenai": EdenAIProvider,
    "anthropic": AnthropicProvider,
    "mistral": MistralProvider,
    "together": TogetherProvider,
    "vercel": VercelProvider,
    "xai": XAIProvider,
    "perplexity": PerplexityProvider,
    "cohere": CohereProvider,
    "ollama": OllamaProvider,
}

_INSTANTIATED_PROVIDERS: dict[str, BaseLLMProvider] = {}


def get_catalog_provider(name: str) -> BaseLLMProvider | None:
    """Retrieves or instantiates a singleton instance of the named provider."""
    clean = name.lower().strip()
    if clean in _INSTANTIATED_PROVIDERS:
        return _INSTANTIATED_PROVIDERS[clean]

    cls = CATALOG_PROVIDERS.get(clean)
    if cls is not None:
        inst = cls()
        _INSTANTIATED_PROVIDERS[clean] = inst
        return inst
    return None


def list_catalog_provider_names() -> list[str]:
    """Returns the names of all registered catalog providers."""
    return list(CATALOG_PROVIDERS.keys())


__all__ = [
    "CATALOG_PROVIDERS",
    "get_catalog_provider",
    "list_catalog_provider_names",
    "GeminiProvider",
    "GroqProvider",
    "OpenRouterProvider",
    "OpenAIProvider",
    "DeepSeekProvider",
    "EdenAIProvider",
    "AnthropicProvider",
    "CloudflareProvider",
    "MistralProvider",
    "TogetherProvider",
    "VercelProvider",
    "XAIProvider",
    "PerplexityProvider",
    "SubQProvider",
    "CohereProvider",
    "OllamaProvider",
]

