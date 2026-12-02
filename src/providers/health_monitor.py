"""
Health Monitor and Diagnostic Engine for LLM Providers (health_monitor.py).

Performs lightweight asynchronous health checks across configured providers:
1. Validates API key presence and endpoint responsiveness
2. Measures round-trip API latency
3. Integrates with CircuitBreaker to update live availability status
"""

from __future__ import annotations

import asyncio
import logging
from typing import Dict

from providers.base import ProviderHealth
from providers.catalog import CATALOG_PROVIDERS, get_catalog_provider
from providers.circuit_breaker import get_circuit_breaker

logger = logging.getLogger("AYU.Providers.HealthMonitor")


async def check_provider_health(provider_name: str) -> ProviderHealth:
    """Checks the health of a specific named provider and updates the circuit breaker."""
    provider = get_catalog_provider(provider_name)
    breaker = get_circuit_breaker()

    if provider is None:
        return ProviderHealth(
            provider_name=provider_name,
            is_healthy=False,
            message=f"Provider '{provider_name}' not found in catalog",
        )

    if not provider.is_configured():
        return ProviderHealth(
            provider_name=provider_name,
            is_healthy=False,
            message=f"Credentials not found in environment ({provider.api_key_env_var})",
        )

    try:
        health = await provider.check_health()
        if health.is_healthy:
            breaker.record_success(provider_name)
        else:
            breaker.record_failure(provider_name, error=health.message, status_code=health.status_code)
        return health
    except Exception as exc:
        breaker.record_failure(provider_name, error=exc)
        return ProviderHealth(
            provider_name=provider_name,
            is_healthy=False,
            message=f"Exception during health check: {exc}",
        )


async def check_all_configured_providers() -> Dict[str, ProviderHealth]:
    """
    Executes parallel asynchronous health checks across all providers configured in .env.
    """
    configured_names = []
    for name in CATALOG_PROVIDERS:
        p = get_catalog_provider(name)
        if p and p.is_configured():
            configured_names.append(name)

    if not configured_names:
        logger.warning("[HealthMonitor] No configured LLM providers detected in .env.")
        return {}

    tasks = [check_provider_health(name) for name in configured_names]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    report: Dict[str, ProviderHealth] = {}
    for name, res in zip(configured_names, results):
        if isinstance(res, ProviderHealth):
            report[name] = res
        else:
            report[name] = ProviderHealth(
                provider_name=name,
                is_healthy=False,
                message=f"Check raised exception: {res}",
            )

    return report


def print_health_report(report: Dict[str, ProviderHealth]) -> None:
    """Prints a structured diagnostic terminal table."""
    print("\n" + "=" * 65)
    print("           AYU LLM PROVIDER HEALTH DIAGNOSTIC REPORT")
    print("=" * 65)
    print(f"{'Provider':<15} | {'Status':<10} | {'Latency':<10} | {'Details':<25}")
    print("-" * 65)

    for name, health in report.items():
        status = "ACTIVE" if health.is_healthy else "FAIL"
        latency = f"{health.latency_ms} ms" if health.latency_ms > 0 else "-"
        msg = health.message[:25]
        print(f"{name:<15} | {status:<10} | {latency:<10} | {msg:<25}")

    print("=" * 65 + "\n")


if __name__ == "__main__":
    import sys
    from pathlib import Path
    _root = Path(__file__).resolve().parents[2]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    from src.core.config import SRC_DIR as src_dir
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        report = loop.run_until_complete(check_all_configured_providers())
        print_health_report(report)
    finally:
        loop.close()

