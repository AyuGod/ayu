"""
Eden AI Aggregator Provider Adapter (edenai.py).

Provides multi-provider LLM routing via Eden AI's V3 OpenAI-compatible API
(https://api.edenai.run/v3/chat/completions).
Supports gpt-4o, claude-3-5-sonnet, gemini-1.5-pro, and mistral-large through a single API key.
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class EdenAIProvider(OpenAICompatibleProvider):
    """Eden AI multi-model aggregator provider."""

    def __init__(
        self,
        base_url: str = "https://api.edenai.run/v3",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "openai/gpt-4o",
            "google/gemini-1.5-pro",
            "anthropic/claude-3-5-sonnet",
            "mistral/mistral-large",
        ]
        esc = escalation_models or [
            "openai/gpt-4o",
            "anthropic/claude-3-5-sonnet",
        ]
        super().__init__(
            name="edenai",
            base_url=base_url,
            api_key_env_var="EDENAI_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["EdenAIProvider"]

