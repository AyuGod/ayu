"""
Direct Mistral AI Provider Adapter (mistral.py).

Provides direct access to Mistral AI models (mistral-large-latest, codestral-latest).
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class MistralProvider(OpenAICompatibleProvider):
    """Direct Mistral AI provider."""

    def __init__(
        self,
        base_url: str = "https://api.mistral.ai/v1",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "mistral-large-latest",
            "codestral-latest",
            "mistral-small-latest",
        ]
        esc = escalation_models or [
            "mistral-large-latest",
        ]
        super().__init__(
            name="mistral",
            base_url=base_url,
            api_key_env_var="MISTRAL_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["MistralProvider"]

