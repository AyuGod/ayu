"""
Multi-Provider Routing and Failover Engine (llm_router.py).

Orchestrates dynamic model completion across the provider ladder:
1. Resolves configured providers from .env (LLM_PROVIDER_ORDER)
2. Filters out disabled/cooldown providers via CircuitBreaker (0ms check)
3. Automatically cascades to the next active provider on 401/402/429/5xx errors
4. Escalates models on stagnation counters from ReAct LoopGuard
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from providers.base import (
    BaseLLMProvider,
    NormalizedLLMResponse,
    read_env_var,
)
from providers.catalog import CATALOG_PROVIDERS, get_catalog_provider
from providers.circuit_breaker import get_circuit_breaker
from routers.prompt_caching import CacheBreakpointPlanner, strip_cache_markers

logger = logging.getLogger("AYU.Routers.LLMRouter")

DEFAULT_CASCADE_ORDER: List[str] = [
    "groq",
    "openrouter",
    "gemini",
    "cloudflare",
    "openai",
    "deepseek",
    "edenai",
    "anthropic",
    "mistral",
    "together",
    "xai",
    "perplexity",
    "cohere",
    "ollama",
]


class ProviderRegistry:
    """Manages provider discovery, order configuration, and availability."""

    def __init__(self) -> None:
        self.breaker = get_circuit_breaker()

    def get_configured_order(self) -> List[str]:
        """Reads LLM_PROVIDER_ORDER from .env, falling back to DEFAULT_CASCADE_ORDER."""
        custom_order = read_env_var("LLM_PROVIDER_ORDER", "")
        if custom_order:
            order = [p.strip().lower() for p in custom_order.split(",") if p.strip()]
            # Append any remaining catalog providers not explicitly listed
            for d in DEFAULT_CASCADE_ORDER:
                if d not in order:
                    order.append(d)
            return order
        return list(DEFAULT_CASCADE_ORDER)

    def get_active_providers(
        self,
        preferred_provider: Optional[str] = None,
    ) -> List[BaseLLMProvider]:
        """
        Returns list of configured and available providers in priority order.
        Filters out any provider currently tripped by the CircuitBreaker.
        """
        order = self.get_configured_order()
        if preferred_provider:
            clean_pref = preferred_provider.lower().strip()
            if clean_pref in order:
                order.remove(clean_pref)
                order.insert(0, clean_pref)

        active: List[BaseLLMProvider] = []
        for name in order:
            provider = get_catalog_provider(name)
            if provider is None:
                continue

            # Must have credentials configured
            if not provider.is_configured():
                continue

            # Must pass Circuit Breaker availability check
            if not self.breaker.is_available(provider.name):
                logger.debug(
                    "[ProviderRegistry] Skipping '%s': %s",
                    provider.name,
                    self.breaker.get_reason(provider.name),
                )
                continue

            active.append(provider)

        return active


_REGISTRY_INSTANCE: Optional[ProviderRegistry] = None


def get_provider_registry() -> ProviderRegistry:
    """Returns the singleton ProviderRegistry instance."""
    global _REGISTRY_INSTANCE
    if _REGISTRY_INSTANCE is None:
        _REGISTRY_INSTANCE = ProviderRegistry()
    return _REGISTRY_INSTANCE


async def dispatch_llm_completion(
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]] = None,
    max_tokens: int = 1000,
    temperature: float = 0.2,
    escalate: bool = False,
    preferred_provider: Optional[str] = None,
    preferred_model: Optional[str] = None,
    enable_prompt_cache: bool = True,
    cache_ttl: str = "5m",
    **kwargs: Any,
) -> NormalizedLLMResponse:
    """
    Universal entry point for LLM chat completions.

    Cascade Pipeline:
    1. Selects active providers in order of preference.
    2. Walks down models within each provider.
    3. On failure (e.g. 402 out of credits), trips circuit breaker and immediately
       cascades to the next active provider without crashing the agent.
    """
    registry = get_provider_registry()
    breaker = registry.breaker
    active_providers = registry.get_active_providers(preferred_provider=preferred_provider)

    if not active_providers:
        # Check if any providers exist in .env at all
        configured_any = [
            name for name in CATALOG_PROVIDERS
            if (p := get_catalog_provider(name)) and p.is_configured()
        ]
        if not configured_any:
            raise RuntimeError(
                "No LLM provider credentials configured in .env. "
                "Please configure at least one API key (e.g. GEMINI_API_KEY, OPENROUTER_API_KEY, GROQ_API_KEY, OPENAI_API_KEY)."
            )
        else:
            raise RuntimeError(
                f"All configured LLM providers are currently tripped or cooling down: {configured_any}"
            )

    last_error: Optional[Exception] = None
    planner = CacheBreakpointPlanner(ttl=cache_ttl)

    for provider in active_providers:
        # Choose model roster (default or escalation)
        models = list(provider.escalation_models if escalate else provider.default_models)
        if preferred_model:
            norm_preferred = provider.normalize_model(preferred_model) if hasattr(provider, "normalize_model") else preferred_model
            if norm_preferred in models:
                models.remove(norm_preferred)
                models.insert(0, norm_preferred)
            elif preferred_model in models:
                models.remove(preferred_model)
                models.insert(0, preferred_model)

        for model in models:
            try:
                if enable_prompt_cache:
                    plan = planner.plan_for_provider(
                        messages,
                        tools,
                        provider_name=provider.name,
                        model_name=model,
                    )
                    req_messages, req_tools = plan.messages, plan.tools
                else:
                    req_messages, req_tools = strip_cache_markers(messages, tools)

                logger.info("[LLMRouter] Attempting completion with provider '%s' (model: '%s')...", provider.name, model)
                response = await provider.complete(
                    messages=req_messages,
                    tools=req_tools,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    **kwargs,
                )
                breaker.record_success(provider.name)
                return response
            except Exception as exc:
                last_error = exc
                status_code = getattr(exc, "status_code", getattr(exc, "code", None))
                state = breaker.record_failure(provider.name, error=exc, status_code=status_code)
                logger.warning(
                    "[LLMRouter] Provider '%s' (model: '%s') failed: %s",
                    provider.name,
                    model,
                    str(exc)[:120],
                )

                # If breaker tripped permanently (e.g. 402 out of credits), break out of this provider immediately
                if not breaker.is_available(provider.name):
                    logger.warning(
                        "[LLMRouter] Provider '%s' is unavailable (%s). Cascading to next provider...",
                        provider.name,
                        breaker.get_reason(provider.name),
                    )
                    break
                # Otherwise, continue to next model in this provider's roster

    raise RuntimeError(
        f"All available LLM providers in cascade ladder exhausted. Last error: {last_error}"
    )


__all__ = [
    "DEFAULT_CASCADE_ORDER",
    "ProviderRegistry",
    "get_provider_registry",
    "dispatch_llm_completion",
]

