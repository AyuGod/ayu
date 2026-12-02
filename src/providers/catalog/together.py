"""
Together AI Provider Adapter (together.py).

Provides access to open-source foundation models hosted on Together AI
(Qwen/Qwen2.5-Coder-32B-Instruct, meta-llama/Llama-3.3-70B-Instruct-Turbo).
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class TogetherProvider(OpenAICompatibleProvider):
    """Together AI inference provider."""

    def __init__(
        self,
        base_url: str = "https://api.together.xyz/v1",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "Qwen/Qwen2.5-Coder-32B-Instruct",
            "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        ]
        esc = escalation_models or [
            "Qwen/Qwen2.5-Coder-32B-Instruct",
        ]
        super().__init__(
            name="together",
            base_url=base_url,
            api_key_env_var="TOGETHER_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["TogetherProvider"]

