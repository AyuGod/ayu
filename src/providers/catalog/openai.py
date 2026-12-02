"""
Direct OpenAI Provider Adapter (openai.py).

Provides direct API access to OpenAI flagship models (gpt-4o, gpt-4o-mini, o3-mini).
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class OpenAIProvider(OpenAICompatibleProvider):
    """Direct OpenAI API provider."""

    def __init__(
        self,
        base_url: str = "https://api.openai.com/v1",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "gpt-4o",
            "gpt-4o-mini",
            "o3-mini",
        ]
        esc = escalation_models or [
            "gpt-4o",
            "o3-mini",
        ]
        super().__init__(
            name="openai",
            base_url=base_url,
            api_key_env_var="OPENAI_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["OpenAIProvider"]

