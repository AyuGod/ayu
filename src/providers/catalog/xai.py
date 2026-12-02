"""
xAI Grok Provider Adapter (xai.py).

Provides direct access to xAI Grok models (grok-2, grok-2-vision).
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class XAIProvider(OpenAICompatibleProvider):
    """xAI Grok API provider."""

    def __init__(
        self,
        base_url: str = "https://api.x.ai/v1",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "grok-2-latest",
            "grok-2-vision-1212",
        ]
        esc = escalation_models or [
            "grok-2-latest",
        ]
        super().__init__(
            name="xai",
            base_url=base_url,
            api_key_env_var="XAI_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["XAIProvider"]

