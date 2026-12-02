"""
Local Ollama / vLLM Provider Adapter (ollama.py).

Provides zero-cost local inference via local OpenAI-compatible endpoints
(e.g. Ollama, LM Studio, vLLM).
Default URL: http://localhost:11434/v1
"""

from __future__ import annotations

from typing import List, Optional

from providers.base import OpenAICompatibleProvider, read_env_var


class OllamaProvider(OpenAICompatibleProvider):
    """Local Ollama / vLLM inference provider."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        url = base_url or read_env_var("OLLAMA_BASE_URL", "http://localhost:11434/v1")
        models = default_models or [
            "llama3.1",
            "qwen2.5-coder",
            "mistral",
        ]
        esc = escalation_models or [
            "qwen2.5-coder",
            "llama3.1",
        ]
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

