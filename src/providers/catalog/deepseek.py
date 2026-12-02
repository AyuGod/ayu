"""
Direct DeepSeek Provider Adapter (deepseek.py).

Provides direct access to DeepSeek models (deepseek-chat, deepseek-reasoner).
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class DeepSeekProvider(OpenAICompatibleProvider):
    """Direct DeepSeek API provider."""

    def __init__(
        self,
        base_url: str = "https://api.deepseek.com/v1",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "deepseek-chat",
            "deepseek-reasoner",
        ]
        esc = escalation_models or [
            "deepseek-reasoner",
        ]
        super().__init__(
            name="deepseek",
            base_url=base_url,
            api_key_env_var="DEEPSEEK_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["DeepSeekProvider"]

