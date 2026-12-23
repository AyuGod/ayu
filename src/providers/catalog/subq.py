"""
Subquadratic (SubQ) Provider Adapter (subq.py).

Provides OpenAI-compatible Chat Completions access via Subquadratic's API
(`https://api.subq.ai/v1`) using `SUBQ_API_KEY`.
Supports optional `SUBQ_BASE_URL` and `SUBQ_MODEL` environment overrides.
"""

from __future__ import annotations

from typing import Any

from providers.base import NormalizedLLMResponse, OpenAICompatibleProvider, read_env_var

DEFAULT_SUBQ_BASE_URL = "https://api.subq.ai/v1"


class SubQProvider(OpenAICompatibleProvider):
    """Subquadratic (SubQ) OpenAI-compatible LLM provider."""

    def __init__(
        self,
        base_url: str | None = None,
        default_models: list[str] | None = None,
        escalation_models: list[str] | None = None,
    ) -> None:
        resolved_base = (
            base_url
            or read_env_var("SUBQ_BASE_URL", DEFAULT_SUBQ_BASE_URL)
            or DEFAULT_SUBQ_BASE_URL
        ).strip()
        env_model = (read_env_var("SUBQ_MODEL", "") or "").strip()

        models = list(default_models) if default_models else [
            "subq-savant-1.5",
            "subq-savant-latest",
            "subq-savant-1.4",
        ]
        if env_model:
            models = [env_model] + [m for m in models if m != env_model]

        esc = list(escalation_models) if escalation_models else [
            "subq-savant-1.5",
            "subq-savant-latest",
        ]
        if env_model and env_model not in esc:
            esc = [env_model] + esc

        super().__init__(
            name="subq",
            base_url=resolved_base,
            api_key_env_var="SUBQ_API_KEY",
            default_models=models,
            escalation_models=esc,
        )

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 1000,
        temperature: float = 1.0,
        **kwargs: Any,
    ) -> NormalizedLLMResponse:
        # Subquadratic Savant models require temperature=1.
        return await super().complete(
            messages=messages,
            tools=tools,
            model=model,
            max_tokens=max_tokens,
            temperature=1.0,
            **kwargs,
        )


__all__ = ["DEFAULT_SUBQ_BASE_URL", "SubQProvider"]

