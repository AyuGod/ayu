"""
Native Cohere Command Provider Adapter (cohere.py).

Implements Cohere V2 Chat API with native tool calling support.
Supports command-r-plus and command-r models with automatic schema translation.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

from providers.base import (
    BaseLLMProvider,
    NormalizedLLMResponse,
    NormalizedToolCall,
    ProviderHealth,
)

logger = logging.getLogger("AYU.Providers.Cohere")


class CohereProvider(BaseLLMProvider):
    """Native Cohere Command adapter implementing BaseLLMProvider."""

    name: str = "cohere"
    api_key_env_var: str = "COHERE_API_KEY"
    default_models: List[str] = [
        "command-r-plus-08-2024",
        "command-r-08-2024",
        "command-r",
    ]
    escalation_models: List[str] = [
        "command-r-plus-08-2024",
    ]

    async def check_health(self) -> ProviderHealth:
        """Validates Cohere API credentials."""
        start_t = time.monotonic()
        key = self.get_api_key()
        if not key:
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=False,
                message="COHERE_API_KEY is not configured in .env",
            )

        try:
            import httpx
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.get(
                    "https://api.cohere.com/v1/models",
                    headers={"Authorization": f"Bearer {key}"},
                )
                latency = (time.monotonic() - start_t) * 1000.0
                if res.status_code == 200:
                    models = [m.get("name") for m in res.json().get("models", [])][:10]
                    return ProviderHealth(
                        provider_name=self.name,
                        is_healthy=True,
                        status_code=200,
                        latency_ms=round(latency, 1),
                        message="Cohere API active",
                        available_models=models,
                    )
                return ProviderHealth(
                    provider_name=self.name,
                    is_healthy=False,
                    status_code=res.status_code,
                    latency_ms=round(latency, 1),
                    message=f"Cohere returned status {res.status_code}: {res.text[:100]}",
                )
        except Exception as exc:
            latency = (time.monotonic() - start_t) * 1000.0
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=False,
                latency_ms=round(latency, 1),
                message=f"Cohere health check error: {exc}",
            )

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        max_tokens: int = 1000,
        temperature: float = 0.2,
        **kwargs: Any,
    ) -> NormalizedLLMResponse:
        """Executes completion via Cohere V2 Chat API."""
        key = self.get_api_key()
        if not key:
            raise ValueError("COHERE_API_KEY is not configured in .env.")

        target_model = model or self.default_models[0]

        cohere_messages = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content") or ""
            if role == "tool":
                cohere_messages.append({
                    "role": "tool",
                    "tool_call_id": m.get("tool_call_id", "call_0"),
                    "content": [{"type": "text", "text": str(content)}],
                })
            else:
                cohere_messages.append({
                    "role": role,
                    "content": [{"type": "text", "text": str(content)}],
                })

        cohere_tools = []
        if tools:
            for t in tools:
                if t.get("type") == "function":
                    cohere_tools.append(t)
                else:
                    cohere_tools.append({
                        "type": "function",
                        "function": {
                            "name": t.get("name"),
                            "description": t.get("description", ""),
                            "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                        },
                    })

        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": cohere_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if cohere_tools:
            payload["tools"] = cohere_tools

        start_t = time.monotonic()
        import httpx

        async with httpx.AsyncClient(timeout=60.0) as client:
            res = await client.post(
                "https://api.cohere.com/v2/chat",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            latency = (time.monotonic() - start_t) * 1000.0

            if res.status_code != 200:
                raise RuntimeError(f"[Cohere] API error ({res.status_code}): {res.text[:200]}")

            data = res.json()

        msg = data.get("message", {})
        text_content = ""
        for item in msg.get("content", []):
            if item.get("type") == "text":
                text_content += item.get("text", "")

        tool_calls: List[NormalizedToolCall] = []
        for tc in msg.get("tool_calls", []):
            fn = tc.get("function", {})
            tool_calls.append(
                NormalizedToolCall(
                    id=tc.get("id", f"call_{len(tool_calls)}"),
                    name=fn.get("name", ""),
                    arguments=fn.get("arguments", "{}"),
                )
            )

        return NormalizedLLMResponse(
            content=text_content.strip() or None,
            tool_calls=tool_calls,
            provider_name=self.name,
            model_name=target_model,
            finish_reason=data.get("finish_reason", "COMPLETE"),
            latency_ms=round(latency, 1),
        )


__all__ = ["CohereProvider"]

