"""
Native Anthropic Claude Provider Adapter (anthropic.py).

Implements native Anthropic Messages API support with tools:
1. Translates system instructions to top-level 'system' parameter
2. Converts canonical tool schemas to Anthropic 'input_schema' format
3. Normalizes content blocks (text + tool_use) to NormalizedLLMResponse
4. Uses official 'anthropic' SDK if installed, with seamless 'httpx' fallback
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
    read_env_var,
)

logger = logging.getLogger("AYU.Providers.Anthropic")


class AnthropicProvider(BaseLLMProvider):
    """Native Anthropic adapter implementing BaseLLMProvider."""

    name: str = "anthropic"
    api_key_env_var: str = "ANTHROPIC_API_KEY"
    default_models: List[str] = [
        "claude-3-7-sonnet-20250219",
        "claude-3-5-sonnet-20241022",
        "claude-3-5-haiku-20241022",
    ]
    escalation_models: List[str] = [
        "claude-3-7-sonnet-20250219",
    ]

    def __init__(self) -> None:
        super().__init__()
        self._client: Any = None

    async def check_health(self) -> ProviderHealth:
        """Validates Anthropic API credentials."""
        start_t = time.monotonic()
        key = self.get_api_key()
        if not key:
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=False,
                message="ANTHROPIC_API_KEY is not configured in .env",
            )

        try:
            import httpx
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.get(
                    "https://api.anthropic.com/v1/models",
                    headers={
                        "x-api-key": key,
                        "anthropic-version": "2023-06-01",
                    },
                )
                latency = (time.monotonic() - start_t) * 1000.0
                if res.status_code == 200:
                    data = res.json().get("data", [])
                    models = [m.get("id") for m in data][:10]
                    return ProviderHealth(
                        provider_name=self.name,
                        is_healthy=True,
                        status_code=200,
                        latency_ms=round(latency, 1),
                        message="Anthropic API active",
                        available_models=models,
                    )
                else:
                    return ProviderHealth(
                        provider_name=self.name,
                        is_healthy=False,
                        status_code=res.status_code,
                        latency_ms=round(latency, 1),
                        message=f"Anthropic returned status {res.status_code}: {res.text[:100]}",
                    )
        except Exception as exc:
            latency = (time.monotonic() - start_t) * 1000.0
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=False,
                latency_ms=round(latency, 1),
                message=f"Anthropic health check failed: {exc}",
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
        """Executes completion via Anthropic Messages API."""
        key = self.get_api_key()
        if not key:
            raise ValueError("ANTHROPIC_API_KEY is not configured in .env.")

        target_model = model or self.default_models[0]

        # 1. Extract system instruction and format user/assistant turns cleanly (str or content-block list)
        system_payload: Any = ""
        anthropic_messages: List[Dict[str, Any]] = []

        def _as_blocks(val: Any) -> List[Dict[str, Any]]:
            if isinstance(val, list):
                out: List[Dict[str, Any]] = []
                for item in val:
                    if isinstance(item, dict):
                        out.append(dict(item))
                    elif item:
                        out.append({"type": "text", "text": str(item)})
                return out
            txt = str(val or "")
            return [{"type": "text", "text": txt}] if txt else []

        for m in messages:
            role = m.get("role", "user")
            content = m.get("content") or ""
            if role == "system":
                system_payload = content
            elif role in ("user", "assistant"):
                anthropic_messages.append({"role": role, "content": content})
            elif role == "tool":
                tool_label = m.get("name", "tool")
                marker = m.get("cache_control")
                obs_text = f"[Observation from {tool_label}]:\n{content}" if isinstance(content, str) else content
                if isinstance(marker, dict):
                    blk = {"type": "text", "text": obs_text if isinstance(obs_text, str) else str(obs_text), "cache_control": dict(marker)}
                    anthropic_messages.append({"role": "user", "content": [blk]})
                else:
                    anthropic_messages.append({"role": "user", "content": obs_text})

        # Ensure turn alternation safely whether content is str or block list
        cleaned_messages: List[Dict[str, Any]] = []
        for m in anthropic_messages:
            if cleaned_messages and cleaned_messages[-1]["role"] == m["role"]:
                prev_c = cleaned_messages[-1]["content"]
                curr_c = m["content"]
                if isinstance(prev_c, str) and isinstance(curr_c, str):
                    cleaned_messages[-1]["content"] = f"{prev_c}\n\n{curr_c}"
                else:
                    cleaned_messages[-1]["content"] = _as_blocks(prev_c) + _as_blocks(curr_c)
            else:
                cleaned_messages.append(m)

        # 2. Format tools for Anthropic (input_schema + optional cache_control)
        anthropic_tools = []
        if tools:
            for t in tools:
                if t.get("type") == "function":
                    fn = t.get("function", {})
                    name = fn.get("name")
                    desc = fn.get("description", "")
                    schema = fn.get("parameters", {"type": "object", "properties": {}})
                else:
                    name = t.get("name")
                    desc = t.get("description", "")
                    schema = t.get("parameters", {"type": "object", "properties": {}})

                if name:
                    tool_obj: Dict[str, Any] = {
                        "name": name,
                        "description": desc,
                        "input_schema": schema,
                    }
                    if isinstance(t.get("cache_control"), dict):
                        tool_obj["cache_control"] = dict(t["cache_control"])
                    anthropic_tools.append(tool_obj)

        payload: Dict[str, Any] = {
            "model": target_model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": cleaned_messages,
        }
        if system_payload:
            payload["system"] = system_payload
        if anthropic_tools:
            payload["tools"] = anthropic_tools

        start_t = time.monotonic()
        import httpx

        async with httpx.AsyncClient(timeout=60.0) as client:
            res = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json=payload,
            )
            latency = (time.monotonic() - start_t) * 1000.0

            if res.status_code != 200:
                raise RuntimeError(
                    f"[Anthropic] API error ({res.status_code}): {res.text[:200]}"
                )

            data = res.json()

        # Extract text and tool_use blocks
        text_parts = []
        tool_calls: List[NormalizedToolCall] = []
        for block in data.get("content", []):
            b_type = block.get("type")
            if b_type == "text":
                text_parts.append(block.get("text", ""))
            elif b_type == "tool_use":
                inp = block.get("input", {})
                tool_calls.append(
                    NormalizedToolCall(
                        id=block.get("id", f"call_{len(tool_calls)}"),
                        name=block.get("name", ""),
                        arguments=json.dumps(inp) if not isinstance(inp, str) else inp,
                    )
                )

        usage = None
        if "usage" in data:
            u = data["usage"]
            usage = {
                "prompt_tokens": u.get("input_tokens", 0),
                "completion_tokens": u.get("output_tokens", 0),
                "total_tokens": u.get("input_tokens", 0) + u.get("output_tokens", 0),
            }

        return NormalizedLLMResponse(
            content="\n".join(text_parts).strip() or None,
            tool_calls=tool_calls,
            provider_name=self.name,
            model_name=target_model,
            finish_reason=data.get("stop_reason", "stop"),
            latency_ms=round(latency, 1),
            usage_tokens=usage,
        )


__all__ = ["AnthropicProvider"]

