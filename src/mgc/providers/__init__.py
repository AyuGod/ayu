# mgc/providers/__init__.py
"""
MGC Gateway Providers Package.
Handles multi-provider AI routing, automatic online/offline mode shifting,
and credential discovery for Anthropic, OpenAI, Gemini, and OpenRouter.
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from typing import Type

import httpx

from .anthropic_provider import AnthropicProvider
from .base import BaseAIProvider
from .gemini_provider import GeminiProvider
from .openai_provider import OpenAIProvider
from .openrouter_provider import OpenRouterProvider

PROVIDERS: dict[str, Type[BaseAIProvider]] = {
    "anthropic": AnthropicProvider,
    "openai": OpenAIProvider,
    "gemini": GeminiProvider,
    "openrouter": OpenRouterProvider,
}


@dataclass
class AIResolution:
    """Represents the resolved runtime AI operational status."""
    effective_mode: str  # "online" | "offline"
    requested_mode: str  # "auto" | "online" | "offline"
    has_internet: bool
    provider_name: str | None
    provider: BaseAIProvider | None
    reason: str


def check_internet(timeout: float = 0.8) -> bool:
    """
    Ultra-fast (<100ms) non-blocking internet connectivity probe.
    Tries UDP/TCP socket probe to DNS root servers, with HTTP fallback.
    """
    for host, port in [("1.1.1.1", 53), ("8.8.8.8", 53)]:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect((host, port))
            sock.close()
            return True
        except OSError:
            continue

    # Fallback to HTTP head
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.head("https://1.1.1.1")
            return resp.status_code < 500
    except Exception:
        return False


def detect_provider(
    explicit_provider: str | None = None,
    api_key: str | None = None,
) -> tuple[str | None, str | None]:
    """
    Inspect environment variables and key format to determine the provider and secret key.
    Detection precedence:
    1. Explicit provider argument / MGC_AI_PROVIDER
    2. Key format fingerprint (sk-ant- -> anthropic, sk-or- -> openrouter, AIza -> gemini, sk- -> openai)
    3. Dedicated environment variables (ANTHROPIC_API_KEY, OPENAI_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY)
    """
    key = (api_key or os.environ.get("MGC_API_KEY", "")).strip()
    prov = (explicit_provider or os.environ.get("MGC_AI_PROVIDER", "")).strip().lower()

    if prov and prov in PROVIDERS:
        if not key:
            key = _get_env_key_for_provider(prov)
        return prov, key or None

    # Key signature inference
    if key:
        if key.startswith("sk-ant-"):
            return "anthropic", key
        if key.startswith("sk-or-"):
            return "openrouter", key
        if key.startswith(("AIza", "AQ.")):
            return "gemini", key
        if key.startswith("sk-"):
            return "openai", key

    # Check dedicated environment keys
    for candidate in ("gemini", "anthropic", "openai", "openrouter"):
        env_key = _get_env_key_for_provider(candidate)
        if env_key:
            return candidate, env_key

    return None, key or None


def _get_env_key_for_provider(provider_name: str) -> str:
    """Look up provider-specific environment variables."""
    match provider_name:
        case "anthropic":
            return os.environ.get("ANTHROPIC_API_KEY", "").strip()
        case "openai":
            return os.environ.get("OPENAI_API_KEY", "").strip()
        case "gemini":
            return (
                os.environ.get("GEMINI_API_KEY", "").strip()
                or os.environ.get("GOOGLE_API_KEY", "").strip()
            )
        case "openrouter":
            return os.environ.get("OPENROUTER_API_KEY", "").strip()
        case _:
            return ""


def get_provider(
    name: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
) -> BaseAIProvider:
    """Instantiate a provider instance given credentials or auto-detected settings."""
    prov_name, key = detect_provider(explicit_provider=name, api_key=api_key)
    if not prov_name or prov_name not in PROVIDERS:
        raise ValueError(
            f"Unable to determine AI provider. Set MGC_API_KEY or one of "
            f"[OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY]."
        )
    if not key:
        raise ValueError(f"No API key available for AI provider '{prov_name}'.")

    cls = PROVIDERS[prov_name]
    custom_model = model or os.environ.get("MGC_AI_MODEL")
    return cls(api_key=key, model=custom_model)


def resolve_ai_mode(
    requested_mode: str | None = None,
    explicit_provider: str | None = None,
    explicit_key: str | None = None,
) -> AIResolution:
    """
    Resolve operational AI mode according to MGC_MODE ('auto', 'online', 'offline').
    Automatically shifts between online AI analysis and offline AST heuristics based on:
    1. Active internet connectivity
    2. Availability and validity of API key / provider
    """
    mode_req = (requested_mode or os.environ.get("MGC_MODE", "auto")).strip().lower()
    if mode_req not in ("auto", "online", "offline"):
        mode_req = "auto"

    if mode_req == "offline":
        return AIResolution(
            effective_mode="offline",
            requested_mode="offline",
            has_internet=False,
            provider_name=None,
            provider=None,
            reason="Explicitly set to offline mode (MGC_MODE=offline)",
        )

    # Check internet
    has_net = check_internet()
    prov_name, key = detect_provider(explicit_provider=explicit_provider, api_key=explicit_key)

    if mode_req == "auto":
        if not has_net:
            return AIResolution(
                effective_mode="offline",
                requested_mode="auto",
                has_internet=False,
                provider_name=prov_name,
                provider=None,
                reason="Auto-shifted to offline: No active internet connection detected",
            )
        if not key or not prov_name:
            return AIResolution(
                effective_mode="offline",
                requested_mode="auto",
                has_internet=True,
                provider_name=None,
                provider=None,
                reason="Auto-shifted to offline: No MGC_API_KEY or provider key configured",
            )
        # Both internet and credentials available! Shift to online!
        try:
            prov_instance = get_provider(name=prov_name, api_key=key)
            return AIResolution(
                effective_mode="online",
                requested_mode="auto",
                has_internet=True,
                provider_name=prov_name,
                provider=prov_instance,
                reason=f"Auto-shifted to online AI mode ({prov_name.capitalize()} / {prov_instance.model})",
            )
        except Exception as exc:
            return AIResolution(
                effective_mode="offline",
                requested_mode="auto",
                has_internet=True,
                provider_name=prov_name,
                provider=None,
                reason=f"Auto-shifted to offline: Provider initialization failed ({exc})",
            )

    # mode_req == "online"
    if not has_net:
        return AIResolution(
            effective_mode="offline",
            requested_mode="online",
            has_internet=False,
            provider_name=prov_name,
            provider=None,
            reason="Online mode failed: No internet connectivity",
        )
    if not key or not prov_name:
        return AIResolution(
            effective_mode="offline",
            requested_mode="online",
            has_internet=True,
            provider_name=None,
            provider=None,
            reason="Online mode failed: Missing API key. Set MGC_API_KEY or provider key",
        )
    try:
        prov_instance = get_provider(name=prov_name, api_key=key)
        return AIResolution(
            effective_mode="online",
            requested_mode="online",
            has_internet=True,
            provider_name=prov_name,
            provider=prov_instance,
            reason=f"Online AI mode active ({prov_name.capitalize()} / {prov_instance.model})",
        )
    except Exception as exc:
        return AIResolution(
            effective_mode="offline",
            requested_mode="online",
            has_internet=True,
            provider_name=prov_name,
            provider=None,
            reason=f"Online mode failed: Provider error ({exc})",
        )


__all__ = [
    "AIResolution",
    "AnthropicProvider",
    "BaseAIProvider",
    "GeminiProvider",
    "OpenAIProvider",
    "OpenRouterProvider",
    "PROVIDERS",
    "check_internet",
    "detect_provider",
    "get_provider",
    "resolve_ai_mode",
]

