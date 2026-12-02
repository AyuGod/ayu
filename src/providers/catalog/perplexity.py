"""
Perplexity Sonar Provider Adapter (perplexity.py).

Provides live online search augmented models via Perplexity's OpenAI-compatible API
(sonar-pro, sonar, sonar-reasoning-pro).
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class PerplexityProvider(OpenAICompatibleProvider):
    """Perplexity API provider."""

    def __init__(
        self,
        base_url: str = "https://api.perplexity.ai",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "sonar-pro",
            "sonar",
            "sonar-reasoning-pro",
        ]
        esc = escalation_models or [
            "sonar-reasoning-pro",
        ]
        super().__init__(
            name="perplexity",
            base_url=base_url,
            api_key_env_var="PERPLEXITY_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["PerplexityProvider"]

