"""
Base Data Contracts and Universal Provider Interfaces.

Defines the core abstractions for multi-provider LLM orchestration:
1. NormalizedToolCall & NormalizedLLMResponse — Uniform output contracts
2. ProviderHealth — Structured health diagnostic schema
3. BaseLLMProvider — Abstract Base Class for all LLM providers
4. OpenAICompatibleProvider — High-performance reusable base for all OpenAI-format endpoints
"""

from __future__ import annotations

import abc
import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

from core.config import ENV_FILE

logger = logging.getLogger("AYU.Providers.Base")


def read_env_var(key: str, default: str = "") -> str:
    """Safely reads an environment variable from os.environ or .env file."""
    val = os.environ.get(key, "").strip()
    if val:
        return val

    env_file = ENV_FILE
    if env_file.exists():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                clean = line.strip()
                if clean.startswith(f"{key}="):
                    val = clean.split("=", 1)[1].strip().strip('"').strip("'")
                    return val
        except Exception as exc:
            logger.warning("[Providers:Base] Failed reading .env: %s", exc)

    return default


class _NormalizedFunctionView:
    def __init__(self, name: str, arguments: str) -> None:
        self.name = name
        self.arguments = arguments


@dataclass
class NormalizedToolCall:
    """Standardized representation of a model tool/function call."""
    id: str
    name: str
    arguments: str  # Valid JSON-formatted string

    @property
    def function(self) -> _NormalizedFunctionView:
        """Compatibility property allowing tc.function.name and tc.function.arguments access."""
        return _NormalizedFunctionView(self.name, self.arguments)


@dataclass
class NormalizedLLMResponse:
    """Uniform model response object consumed by ReAct agents and companions."""
    content: str | None
    tool_calls: list[NormalizedToolCall] = field(default_factory=list)
    provider_name: str = ""
    model_name: str = ""
    finish_reason: str = "stop"
    latency_ms: float = 0.0
    usage_tokens: dict[str, int] | None = None

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


@dataclass
class ProviderHealth:
    """Diagnostic health status for an LLM provider."""
    provider_name: str
    is_healthy: bool
    status_code: int | None = None
    latency_ms: float = 0.0
    message: str = "OK"
    available_models: list[str] = field(default_factory=list)


class BaseLLMProvider(abc.ABC):
    """Abstract Base Class for every LLM provider adapter."""

    name: str
    api_key_env_var: str
    default_models: list[str]
    escalation_models: list[str]

    def __init__(self) -> None:
        if not hasattr(self, "name"):
            self.name = self.__class__.__name__.lower()
        if not hasattr(self, "default_models"):
            self.default_models = []
        if not hasattr(self, "escalation_models"):
            self.escalation_models = self.default_models

    def get_api_key(self) -> str:
        """Retrieves active API key from environment or .env."""
        if not self.api_key_env_var:
            return ""
        return read_env_var(self.api_key_env_var)

    def normalize_model(self, model: str) -> str:
        """Hook for providers to canonicalize alias model names."""
        return model.strip() if model else ""

    def is_configured(self) -> bool:
        """Returns True if the required credentials exist."""
        return bool(self.get_api_key())

    @abc.abstractmethod
    async def check_health(self) -> ProviderHealth:
        """Performs a lightweight verification ping or models check."""
        pass

    @abc.abstractmethod
    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 1000,
        temperature: float = 0.2,
        **kwargs: Any,
    ) -> NormalizedLLMResponse:
        """Executes a chat completion and returns a NormalizedLLMResponse."""
        pass


class OpenAICompatibleProvider(BaseLLMProvider):
    """
    Universal reusable adapter for any provider adhering to OpenAI Chat Completions API.
    Used by Groq, OpenRouter, OpenAI, DeepSeek, Together, Mistral, xAI, Perplexity, and Ollama.
    """

    def __init__(
        self,
        name: str,
        base_url: str,
        api_key_env_var: str,
        default_models: list[str],
        escalation_models: list[str] | None = None,
        default_headers: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key_env_var = api_key_env_var
        self.default_models = list(default_models)
        self.escalation_models = list(escalation_models or default_models)
        self.default_headers = default_headers or {}
        self._client: Any = None
        self._client_loop: asyncio.AbstractEventLoop | None = None
        super().__init__()

    def _get_async_client(self) -> Any:
        """Instantiates or reuses an AsyncOpenAI client bound to the active event loop."""
        try:
            current_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        if (
            self._client is not None
            and current_loop is not None
            and self._client_loop is current_loop
            and not current_loop.is_closed()
        ):
            return self._client

        from openai import AsyncOpenAI
        api_key = self.get_api_key() or "dummy_key_for_local"
        self._client = AsyncOpenAI(
            base_url=self.base_url,
            api_key=api_key,
            default_headers=self.default_headers,
            timeout=45.0,
        )
        self._client_loop = current_loop
        return self._client

    async def check_health(self) -> ProviderHealth:
        """Performs an async health check by listing models or testing endpoint connection."""
        start_t = time.monotonic()
        if not self.is_configured() and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=False,
                message=f"Missing required environment variable: {self.api_key_env_var}",
            )

        try:
            client = self._get_async_client()
            models_res = await client.models.list()
            latency = (time.monotonic() - start_t) * 1000.0
            model_ids = [m.id for m in getattr(models_res, "data", [])][:10]
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=True,
                status_code=200,
                latency_ms=round(latency, 1),
                message="Connection active",
                available_models=model_ids,
            )
        except Exception as exc:
            latency = (time.monotonic() - start_t) * 1000.0
            err_msg = str(exc)
            status_code = getattr(exc, "status_code", None)
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=False,
                status_code=status_code,
                latency_ms=round(latency, 1),
                message=f"Health check failed: {err_msg[:120]}",
            )

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 1000,
        temperature: float = 0.2,
        **kwargs: Any,
    ) -> NormalizedLLMResponse:
        """Executes completion via AsyncOpenAI client and returns NormalizedLLMResponse."""
        client = self._get_async_client()
        selected_model = model or (self.default_models[0] if self.default_models else "gpt-4o")

        req_kwargs: dict[str, Any] = {
            "model": selected_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        # Include tools formatted for OpenAI if provided
        if tools:
            openai_tools = []
            for t in tools:
                if t.get("type") == "function":
                    openai_tools.append(t)
                else:
                    openai_tools.append({
                        "type": "function",
                        "function": {
                            "name": t.get("name"),
                            "description": t.get("description", ""),
                            "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                        },
                    })
            req_kwargs["tools"] = openai_tools

        start_t = time.monotonic()
        res = await client.chat.completions.create(**req_kwargs)
        latency = (time.monotonic() - start_t) * 1000.0

        if not res or not res.choices:
            raise RuntimeError(f"[{self.name}] Empty response returned from model {selected_model}")

        choice = res.choices[0]
        msg = choice.message
        content = getattr(msg, "content", None)

        tool_calls: list[NormalizedToolCall] = []
        raw_tc = getattr(msg, "tool_calls", None) or []
        for tc in raw_tc:
            fn = tc.function
            tool_calls.append(
                NormalizedToolCall(
                    id=getattr(tc, "id", f"call_{len(tool_calls)}"),
                    name=fn.name,
                    arguments=fn.arguments if isinstance(fn.arguments, str) else json.dumps(fn.arguments),
                )
            )

        usage = None
        if hasattr(res, "usage") and res.usage:
            usage = {
                "prompt_tokens": getattr(res.usage, "prompt_tokens", 0),
                "completion_tokens": getattr(res.usage, "completion_tokens", 0),
                "total_tokens": getattr(res.usage, "total_tokens", 0),
            }

        return NormalizedLLMResponse(
            content=content,
            tool_calls=tool_calls,
            provider_name=self.name,
            model_name=selected_model,
            finish_reason=getattr(choice, "finish_reason", "stop"),
            latency_ms=round(latency, 1),
            usage_tokens=usage,
        )


__all__ = [
    "read_env_var",
    "NormalizedToolCall",
    "NormalizedLLMResponse",
    "ProviderHealth",
    "BaseLLMProvider",
    "OpenAICompatibleProvider",
]
