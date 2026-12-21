"""
Local Ollama / vLLM Provider Adapter (ollama.py).

Provides zero-cost local inference via local OpenAI-compatible endpoints
(e.g. Ollama, LM Studio, vLLM).
Default URL: http://localhost:11434/v1
"""

from __future__ import annotations

from providers.base import OpenAICompatibleProvider, read_env_var


class OllamaProvider(OpenAICompatibleProvider):
    """Local Ollama / vLLM inference provider."""

    def __init__(
        self,
        base_url: str | None = None,
        default_models: list[str] | None = None,
        escalation_models: list[str] | None = None,
    ) -> None:
        url = (base_url or read_env_var("OLLAMA_BASE_URL", "http://localhost:11434/v1") or "http://localhost:11434/v1").strip()
        env_model = (read_env_var("OLLAMA_MODEL", "") or "").strip()
        models = list(default_models) if default_models else [
            "qwen3.5:2b",
            "qwen2.5-coder",
            "llama3.1",
            "mistral",
        ]
        if env_model:
            models = [env_model] + [m for m in models if m != env_model]
        esc = list(escalation_models) if escalation_models else [
            "qwen3.5:2b",
            "qwen2.5-coder",
            "llama3.1",
        ]
        if env_model and env_model not in esc:
            esc = [env_model] + esc
        super().__init__(
            name="ollama",
            base_url=url,
            api_key_env_var="OLLAMA_API_KEY",
            default_models=models,
            escalation_models=esc,
        )

    def is_configured(self) -> bool:
        """Ollama is considered configured if OLLAMA_BASE_URL is set or OLLAMA_ENABLED=true."""
        enabled = read_env_var("OLLAMA_ENABLED", "").lower()
        if enabled in ("true", "1", "yes"):
            return True
        return bool(read_env_var("OLLAMA_BASE_URL"))


__all__ = ["OllamaProvider"]

