"""
OpenRouter Aggregator Provider Adapter (openrouter.py).

Provides broad model routing through OpenRouter's OpenAI-compatible API.
Supports gpt-4o, deepseek-chat, deepseek-r1, llama-3.3-70b, and openrouter/auto.
Automatically attaches required OpenRouter HTTP headers (HTTP-Referer, X-Title).
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider


class OpenRouterProvider(OpenAICompatibleProvider):
    """OpenRouter aggregator inference provider."""

    def __init__(
        self,
        base_url: str = "https://openrouter.ai/api/v1",
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        models = default_models or [
            "openai/gpt-4o",
            "deepseek/deepseek-chat",
            "google/gemini-2.0-flash-exp:free",
            "openrouter/auto",
        ]
        esc = escalation_models or [
            "openai/gpt-4o",
            "deepseek/deepseek-r1:free",
            "openrouter/auto",
        ]
        headers = {
            "HTTP-Referer": "https://github.com/AYU-ai-companion",
            "X-Title": "AYU ReAct Engine",
        }
        super().__init__(
            name="openrouter",
            base_url=base_url,
            api_key_env_var="OPENROUTER_API_KEY",
            default_models=models,
            escalation_models=esc,
            default_headers=headers,
        )


__all__ = ["OpenRouterProvider"]

