"""
Groq LPU Provider Adapter (groq.py).

Provides ultra-fast inference via Groq's OpenAI-compatible API.
Supports Llama-3.3-70b-versatile, DeepSeek-R1-Distill-Llama-70b, and Llama-3.1-8b-instant.
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class GroqProvider(OpenAICompatibleProvider):
    """Groq LPU high-speed inference provider."""

    def __init__(
        self,
        base_url: str = "https://api.groq.com/openai/v1",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "llama-3.3-70b-versatile",
            "deepseek-r1-distill-llama-70b",
            "llama-3.1-8b-instant",
        ]
        esc = escalation_models or [
            "deepseek-r1-distill-llama-70b",
            "llama-3.3-70b-versatile",
        ]
        super().__init__(
            name="groq",
            base_url=base_url,
            api_key_env_var="GROQ_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["GroqProvider"]

