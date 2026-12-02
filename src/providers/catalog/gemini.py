"""
Native Google Gemini Provider Adapter (gemini.py).

Uses the official google-genai SDK to interface with Gemini 3.8 Flash,
Gemini 3.1 Flash Lite, and Gemini Pro models.
Handles Gemini-specific schemas:
1. Translates OpenAI/canonical tools to types.FunctionDeclaration with uppercase types
2. Maps message history to types.Content preserving role turn alternation
3. Suppresses thought-signature errors by formatting tool observations as plain context
"""

from __future__ import annotations

import asyncio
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

logger = logging.getLogger("AYU.Providers.Gemini")


def _convert_schema_to_gemini(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively converts lowercase json schema types to uppercase Gemini types."""
    res = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            res[k] = v.upper()
        elif isinstance(v, dict):
            res[k] = _convert_schema_to_gemini(v)
        elif isinstance(v, list):
            res[k] = [_convert_schema_to_gemini(i) if isinstance(i, dict) else i for i in v]
        else:
            res[k] = v
    return res


class GeminiProvider(BaseLLMProvider):
    """Native Google Gemini adapter implementing BaseLLMProvider."""

    name: str = "gemini"
    api_key_env_var: str = "GEMINI_API_KEY"
    fallback_model: str = "gemma-4-31b-it"
    default_models: List[str] = [
        "gemini-3.8-flash",
        "gemini-3.1-flash-lite",
        "gemma-4-31b-it",
        "gemini-flash-latest",
    ]
    escalation_models: List[str] = [
        "gemini-3.8-flash",
        "gemini-3.1-flash-lite",
        "gemma-4-31b-it",
    ]

    def __init__(self) -> None:
        super().__init__()
        self._client: Any = None

    def normalize_model(self, model: str) -> str:
        """Normalizes model aliases such as 'gemma 4 31b' to official 'gemma-4-31b-it'."""
        cleaned = (model or "").strip()
        lower = cleaned.lower()
        if lower in (
            "gemma 4 31b",
            "gemma 4 31b it",
            "gemma-4-31b",
            "gemma-4-31b-it",
            "gemma_4_31b",
            "gemma_4_31b_it",
        ):
            return self.fallback_model
        return cleaned

    def get_api_key(self) -> str:
        """Retrieves provider key strictly from GEMINI_API_KEY in .env (or GOOGLE_API_KEY).
        Explicitly isolates this from GEMINI_API_KEY_MAIN, which is reserved for Main AYU voice.
        """
        return read_env_var("GEMINI_API_KEY") or read_env_var("GOOGLE_API_KEY")

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        key = self.get_api_key()
        if not key:
            raise RuntimeError(
                f"[{self.name}] No API key configured. "
                f"Set '{self.api_key_env_var}' in .env"
            )
        from speech.gemini import create_gemini_client
        self._client = create_gemini_client(timeout_ms=60_000, key=key)
        return self._client

    async def check_health(self) -> ProviderHealth:
        """Validates API key by querying active Gemini models."""
        start_t = time.monotonic()
        if not self.is_configured():
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=False,
                message="Neither GEMINI_API_KEY nor GOOGLE_API_KEY is configured in .env",
            )

        try:
            client = self._get_client()
            models_res = await asyncio.to_thread(client.models.list)
            latency = (time.monotonic() - start_t) * 1000.0
            available = [m.name for m in models_res][:10] if hasattr(models_res, "__iter__") else []
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=True,
                status_code=200,
                latency_ms=round(latency, 1),
                message="Google Gemini API active",
                available_models=available,
            )
        except Exception as exc:
            latency = (time.monotonic() - start_t) * 1000.0
            return ProviderHealth(
                provider_name=self.name,
                is_healthy=False,
                latency_ms=round(latency, 1),
                message=f"Gemini health check error: {exc}",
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
        """Executes completion via google.genai Client."""
        from google.genai import types

        client = self._get_client()
        target_model = self.normalize_model(model or self.default_models[0])

        # 1. Transform messages to types.Content with strict turn alternation
        raw_contents = []
        system_inst = ""
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content") or ""
            if role == "system":
                system_inst = content
            elif role == "user":
                raw_contents.append(types.Content(role="user", parts=[types.Part.from_text(text=content)]))
            elif role == "assistant":
                text_val = content or ""
                tc_notes = []
                for tc in m.get("tool_calls", []):
                    fn = tc.get("function", {})
                    tc_notes.append(f"Action: {fn.get('name')} with args: {fn.get('arguments')}")
                combined_msg = text_val
                if tc_notes:
                    combined_msg = f"{text_val}\n" + "\n".join(tc_notes) if text_val else "\n".join(tc_notes)
                raw_contents.append(
                    types.Content(
                        role="model",
                        parts=[types.Part.from_text(text=combined_msg.strip() or "Executing action...")],
                    )
                )
            elif role == "tool":
                tool_label = m.get("name", "tool")
                raw_contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_text(text=f"[Observation from {tool_label}]:\n{content}")
                        ],
                    )
                )

        # Merge consecutive turns with the same role
        contents: List[types.Content] = []
        for c in raw_contents:
            if contents and contents[-1].role == c.role:
                contents[-1].parts.extend(c.parts)
            else:
                contents.append(c)

        # 2. Transform tools to types.FunctionDeclaration
        gemini_tools = []
        if tools:
            for t in tools:
                if t.get("type") == "function":
                    fn = t.get("function", {})
                    name = fn.get("name")
                    desc = fn.get("description", "")
                    params = _convert_schema_to_gemini(fn.get("parameters", {}))
                else:
                    name = t.get("name")
                    desc = t.get("description", "")
                    params = _convert_schema_to_gemini(t.get("parameters", {}))

                if name:
                    gemini_tools.append(
                        types.FunctionDeclaration(
                            name=name,
                            description=desc,
                            parameters=params,
                        )
                    )

        config = types.GenerateContentConfig(
            system_instruction=system_inst if system_inst else None,
            tools=[types.Tool(function_declarations=gemini_tools)] if gemini_tools else None,
            temperature=temperature,
        )

        start_t = time.monotonic()
        try:
            res = await asyncio.to_thread(
                client.models.generate_content,
                model=target_model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            # Fallback to Gemma 4 31B if primary model fails and wasn't explicitly requested as a non-default
            if (model is None or model == self.default_models[0]) and target_model != self.fallback_model:
                logger.warning(
                    f"[Gemini] Primary model '{target_model}' failed ({exc}). Falling back to '{self.fallback_model}'..."
                )
                target_model = self.fallback_model
                res = await asyncio.to_thread(
                    client.models.generate_content,
                    model=target_model,
                    contents=contents,
                    config=config,
                )
            else:
                raise
        latency = (time.monotonic() - start_t) * 1000.0

        if not res:
            raise RuntimeError(f"[Gemini] Empty response received from model '{target_model}'")

        # Extract function calls
        fcalls = []
        if hasattr(res, "function_calls") and res.function_calls:
            fcalls = list(res.function_calls)
        elif getattr(res, "candidates", None) and res.candidates[0].content and res.candidates[0].content.parts:
            for p in res.candidates[0].content.parts:
                if getattr(p, "function_call", None):
                    fcalls.append(p.function_call)

        tool_calls: List[NormalizedToolCall] = []
        for i, fc in enumerate(fcalls):
            call_id = f"gemini_call_{i}"
            args_str = json.dumps(fc.args or {}) if not isinstance(fc.args, str) else fc.args
            tool_calls.append(NormalizedToolCall(id=call_id, name=fc.name, arguments=args_str))

        # Extract text content (suppressing internal thinking parts)
        text_content = ""
        if getattr(res, "candidates", None) and res.candidates[0].content and res.candidates[0].content.parts:
            text_parts = [
                p.text for p in res.candidates[0].content.parts
                if getattr(p, "text", None) and not getattr(p, "thought", False)
            ]
            text_content = "\n".join(text_parts).strip()
        if not text_content and not tool_calls:
            try:
                text_content = res.text or ""
            except Exception:
                text_content = ""

        finish_reason = "stop"
        if getattr(res, "candidates", None) and res.candidates:
            finish_reason = str(getattr(res.candidates[0], "finish_reason", "stop"))

        return NormalizedLLMResponse(
            content=text_content or None,
            tool_calls=tool_calls,
            provider_name=self.name,
            model_name=target_model,
            finish_reason=finish_reason,
            latency_ms=round(latency, 1),
        )


__all__ = ["GeminiProvider"]

