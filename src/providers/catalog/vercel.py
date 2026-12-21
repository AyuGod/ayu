"""
Vercel AI Gateway Provider Adapter (vercel.py).

Routes OpenAI-compatible Chat Completions requests through Vercel AI Gateway
(`https://ai-gateway.vercel.sh/v1`) using `VERCEL_API_KEY`.
Supports optional `VERCEL_AI_GATEWAY_MODEL` and `VERCEL_AI_GATEWAY_BASE_URL`
environment overrides.
"""

from __future__ import annotations

from providers.base import OpenAICompatibleProvider, read_env_var

DEFAULT_VERCEL_GATEWAY_URL = "https://ai-gateway.vercel.sh/v1"


class VercelProvider(OpenAICompatibleProvider):
    """Vercel AI Gateway OpenAI-compatible multi-model provider."""

    def __init__(
        self,
        base_url: str | None = None,
        default_models: list[str] | None = None,
        escalation_models: list[str] | None = None,
    ) -> None:
        resolved_base = (
            base_url
            or read_env_var("VERCEL_AI_GATEWAY_BASE_URL", DEFAULT_VERCEL_GATEWAY_URL)
            or DEFAULT_VERCEL_GATEWAY_URL
        ).strip()
        env_model = (read_env_var("VERCEL_AI_GATEWAY_MODEL", "") or "").strip()

        models = list(default_models) if default_models else [
            "openai/gpt-4o",
            "anthropic/claude-sonnet-4",
            "google/gemini-2.5-flash",
            "deepseek/deepseek-chat",
        ]
        if env_model:
            models = [env_model] + [m for m in models if m != env_model]

        esc = list(escalation_models) if escalation_models else [
            "anthropic/claude-sonnet-4",
            "openai/gpt-4o",
            "google/gemini-2.5-pro",
        ]
        if env_model and env_model not in esc:
            esc = [env_model] + esc

        super().__init__(
            name="vercel",
            base_url=resolved_base,
            api_key_env_var="VERCEL_API_KEY",
            default_models=models,
            escalation_models=esc,
        )


__all__ = ["DEFAULT_VERCEL_GATEWAY_URL", "VercelProvider"]

