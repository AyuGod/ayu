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
from typing import Any

from providers.base import (
    BaseLLMProvider,
    NormalizedLLMResponse,
    read_env_var,
)
from providers.catalog import CATALOG_PROVIDERS, get_catalog_provider
from providers.circuit_breaker import get_circuit_breaker
from routers.fault_taxonomy import FaultCategory, classify_provider_fault
from routers.payload_repair import PayloadRepairEngine, RepairAttemptState
from routers.prompt_caching import CacheBreakpointPlanner, strip_cache_markers

logger = logging.getLogger("AYU.Routers.LLMRouter")

DEFAULT_CASCADE_ORDER: list[str] = [
    "subq",
    "groq",
    "openrouter",
    "vercel",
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

    def get_configured_order(self) -> list[str]:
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
        preferred_provider: str | None = None,
    ) -> list[BaseLLMProvider]:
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

        active: list[BaseLLMProvider] = []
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


_REGISTRY_INSTANCE: ProviderRegistry | None = None


def get_provider_registry() -> ProviderRegistry:
    """Returns the singleton ProviderRegistry instance."""
    global _REGISTRY_INSTANCE
    if _REGISTRY_INSTANCE is None:
        _REGISTRY_INSTANCE = ProviderRegistry()
    return _REGISTRY_INSTANCE


async def dispatch_llm_completion(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = 1000,
    temperature: float = 0.2,
    escalate: bool = False,
    preferred_provider: str | None = None,
    preferred_model: str | None = None,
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

    last_error: Exception | None = None
    planner = CacheBreakpointPlanner(ttl=cache_ttl)
    repair_state = RepairAttemptState()
    working_messages = list(messages)
    working_tools = list(tools) if tools is not None else None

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
            for _repair_pass in range(3):
                try:
                    if enable_prompt_cache:
                        plan = planner.plan_for_provider(
                            working_messages,
                            working_tools,
                            provider_name=provider.name,
                            model_name=model,
                        )
                        req_messages, req_tools = plan.messages, plan.tools
                    else:
                        req_messages, req_tools = strip_cache_markers(working_messages, working_tools)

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
                    fault = classify_provider_fault(exc, provider_name=provider.name, model_name=model)
                    logger.warning(
                        "[LLMRouter] Provider '%s' (model: '%s') fault [%s]: %s",
                        provider.name,
                        model,
                        fault.category.value,
                        str(exc)[:120],
                    )

                    if fault.should_repair_payload and PayloadRepairEngine.repair_for_classification(
                        fault,
                        messages=working_messages,
                        tools=working_tools,
                        state=repair_state,
                    ):
                        logger.info(
                            "[LLMRouter] Repaired payload in-place for '%s' (%s); retrying same route.",
                            fault.category.value,
                            model,
                        )
                        continue

                    if fault.should_abort:
                        raise RuntimeError(
                            f"Non-retryable fault ({fault.category.value}) on {provider.name}/{model}: {exc}"
                        ) from exc

                    if fault.should_compress:
                        raise RuntimeError(
                            f"Context overflow ({fault.category.value}) on {provider.name}/{model}: {exc}"
                        ) from exc

                    if fault.category in (
                        FaultCategory.RATE_LIMIT_UPSTREAM,
                        FaultCategory.WAF_BLOCKED,
                        FaultCategory.REGION_BLOCKED,
                        FaultCategory.MODEL_NOT_FOUND,
                    ):
                        break

                    breaker.record_failure(provider.name, error=exc, status_code=fault.status_code)

                    if not breaker.is_available(provider.name):
                        logger.warning(
                            "[LLMRouter] Provider '%s' is unavailable (%s). Cascading to next provider...",
                            provider.name,
                            breaker.get_reason(provider.name),
                        )
                        break
                    break

    raise RuntimeError(
        f"All available LLM providers in cascade ladder exhausted. Last error: {last_error}"
    )


__all__ = [
    "DEFAULT_CASCADE_ORDER",
    "ProviderRegistry",
    "get_provider_registry",
    "dispatch_llm_completion",
]

