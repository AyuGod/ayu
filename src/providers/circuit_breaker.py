"""
Circuit Breaker and Health State Manager for LLM Providers.

Implements fail-fast routing to prevent latency penalties:
1. Detects permanent failures (401 Bad Auth, 402 Payment Required / Insufficient Credits)
   and trips the breaker to permanently bypass the provider for the session.
2. Detects transient failures (429 Rate Limits, 502/503 Service Overloads)
   and places the provider into a temporary cooldown window.
3. Provides sub-millisecond in-memory availability checks (is_available).
"""

from __future__ import annotations

import enum
import logging
import time

logger = logging.getLogger("AYU.Providers.CircuitBreaker")


class ProviderState(enum.Enum):
    ACTIVE = "ACTIVE"
    COOLDOWN = "COOLDOWN"
    DISABLED_PERMANENT = "DISABLED_PERMANENT"


class CircuitBreaker:
    """Tracks provider health, trips breakers on error codes, and enforces cooldowns."""

    def __init__(
        self,
        rate_limit_cooldown_seconds: float = 60.0,
        server_error_cooldown_seconds: float = 30.0,
        connection_error_cooldown_seconds: float = 300.0,
        max_consecutive_transient_failures: int = 3,
    ) -> None:
        self.rate_limit_cooldown = rate_limit_cooldown_seconds
        self.server_error_cooldown = server_error_cooldown_seconds
        self.connection_error_cooldown = connection_error_cooldown_seconds
        self.max_transient_failures = max_consecutive_transient_failures

        # State mapping: provider_name -> ProviderState
        self._states: dict[str, ProviderState] = {}
        # Cooldown deadlines: provider_name -> timestamp
        self._cooldown_until: dict[str, float] = {}
        # Consecutive failure counters
        self._consecutive_errors: dict[str, int] = {}
        # Reasons for disability
        self._trip_reasons: dict[str, str] = {}

    def is_available(self, provider_name: str) -> bool:
        """Instant in-memory check to see if a provider is eligible for requests."""
        clean = provider_name.lower().strip()
        state = self._states.get(clean, ProviderState.ACTIVE)

        if state == ProviderState.DISABLED_PERMANENT:
            return False

        if state == ProviderState.COOLDOWN:
            deadline = self._cooldown_until.get(clean, 0.0)
            now = time.monotonic()
            if now >= deadline:
                # Half-open: allow one probe request
                logger.info("[CircuitBreaker] Provider '%s' cooldown expired. Restoring to ACTIVE probe.", clean)
                self._states[clean] = ProviderState.ACTIVE
                self._consecutive_errors[clean] = 0
                return True
            return False

        return True

    def get_reason(self, provider_name: str) -> str:
        """Returns the rationale for why a provider is disabled or cooling down."""
        clean = provider_name.lower().strip()
        return self._trip_reasons.get(clean, "Healthy")

    def record_success(self, provider_name: str) -> None:
        """Resets error counters upon a verified successful model response."""
        clean = provider_name.lower().strip()
        self._states[clean] = ProviderState.ACTIVE
        self._consecutive_errors[clean] = 0
        self._trip_reasons.pop(clean, None)

    def record_failure(
        self,
        provider_name: str,
        error: Exception | str,
        status_code: int | None = None,
    ) -> ProviderState:
        """
        Analyzes the failure and transitions the provider into COOLDOWN or DISABLED_PERMANENT.
        """
        clean = provider_name.lower().strip()
        err_str = str(error).lower()
        now = time.monotonic()

        # 1. Unrecoverable: 401 Unauthorized / Invalid Key
        if status_code == 401 or "401" in err_str or "unauthorized" in err_str or "invalid api key" in err_str:
            self._states[clean] = ProviderState.DISABLED_PERMANENT
            reason = f"Permanent Trip: Invalid API credentials ({error})"
            self._trip_reasons[clean] = reason
            logger.warning("[CircuitBreaker] %s for provider '%s'. Permanently disabled.", reason, clean)
            return ProviderState.DISABLED_PERMANENT

        # 2. Unrecoverable: 402 Payment Required / Credits Exhausted
        if (
            status_code == 402
            or "402" in err_str
            or "payment required" in err_str
            or "credits" in err_str
            or "insufficient balance" in err_str
            or "credit balance" in err_str
        ):
            self._states[clean] = ProviderState.DISABLED_PERMANENT
            reason = f"Permanent Trip: Credit balance exhausted ({error})"
            self._trip_reasons[clean] = reason
            logger.warning("[CircuitBreaker] %s for provider '%s'. Permanently disabled.", reason, clean)
            return ProviderState.DISABLED_PERMANENT

        # 3. Transient: 429 Rate Limit / Quota Exceeded
        if status_code == 429 or "429" in err_str or "rate limit" in err_str or "resource_exhausted" in err_str:
            self._states[clean] = ProviderState.COOLDOWN
            self._cooldown_until[clean] = now + self.rate_limit_cooldown
            reason = f"Cooldown ({self.rate_limit_cooldown}s): Rate limit reached ({error})"
            self._trip_reasons[clean] = reason
            logger.warning("[CircuitBreaker] %s for provider '%s'.", reason, clean)
            return ProviderState.COOLDOWN

        # 3b. Fail-fast: Unreachable / connection refused (e.g. local Ollama not running)
        if any(
            token in err_str
            for token in (
                "connection error",
                "connection refused",
                "winerror 10061",
                "failed to establish",
                "connecterror",
            )
        ):
            self._states[clean] = ProviderState.COOLDOWN
            self._cooldown_until[clean] = now + self.connection_error_cooldown
            reason = f"Cooldown ({self.connection_error_cooldown}s): Unreachable provider ({error})"
            self._trip_reasons[clean] = reason
            logger.warning("[CircuitBreaker] %s for provider '%s'.", reason, clean)
            return ProviderState.COOLDOWN

        # 4. Consecutive Errors (500, 502, 503, 504, Timeout)
        errors = self._consecutive_errors.get(clean, 0) + 1
        self._consecutive_errors[clean] = errors

        if errors >= self.max_transient_failures:
            self._states[clean] = ProviderState.COOLDOWN
            self._cooldown_until[clean] = now + self.server_error_cooldown
            reason = f"Cooldown ({self.server_error_cooldown}s): {errors} consecutive errors ({error})"
            self._trip_reasons[clean] = reason
            logger.warning("[CircuitBreaker] %s for provider '%s'.", reason, clean)
            return ProviderState.COOLDOWN

        return self._states.get(clean, ProviderState.ACTIVE)

    def reset(self, provider_name: str | None = None) -> None:
        """Resets breaker state for a specific provider or all providers."""
        if provider_name:
            clean = provider_name.lower().strip()
            self._states.pop(clean, None)
            self._cooldown_until.pop(clean, None)
            self._consecutive_errors.pop(clean, None)
            self._trip_reasons.pop(clean, None)
        else:
            self._states.clear()
            self._cooldown_until.clear()
            self._consecutive_errors.clear()
            self._trip_reasons.clear()


_GLOBAL_CIRCUIT_BREAKER: CircuitBreaker | None = None


def get_circuit_breaker() -> CircuitBreaker:
    """Returns the singleton CircuitBreaker instance."""
    global _GLOBAL_CIRCUIT_BREAKER
    if _GLOBAL_CIRCUIT_BREAKER is None:
        _GLOBAL_CIRCUIT_BREAKER = CircuitBreaker()
    return _GLOBAL_CIRCUIT_BREAKER


__all__ = [
    "ProviderState",
    "CircuitBreaker",
    "get_circuit_breaker",
]

