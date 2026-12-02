"""
Provider-Safe Ephemeral Prompt Caching Planner (prompt_caching.py).

Operates strictly on request-local copies inside `llm_router.py`:
- Canonical `ReActAgent` messages always stay plain strings (`gemini`, `groq`,
  `openai`, and `ollama` never see structured `cache_control` block lists).
- Cache-capable routes (`anthropic`, `openrouter` Anthropic-family endpoints) get
  up to 4 `ephemeral` breakpoints placed on the static system prompt and the most
  recent completed turns/tools, maximizing KV-cache hits across multi-turn loops.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

_CACHE_CAPABLE_PROVIDERS = frozenset({"anthropic", "openrouter"})
_FIVE_MIN_ONLY_KEYWORDS = ("qwen", "minimax", "alibaba", "opencode-zen")


@dataclass(frozen=True)
class RequestCacheBundle:
    """Request-local decorated copies of messages and tools for one provider call."""

    messages: List[Dict[str, Any]]
    tools: Optional[List[Dict[str, Any]]]
    applied_breakpoints: int = 0


def clamp_cache_ttl(ttl: Optional[str], *, provider_name: str = "", model_name: str = "") -> str:
    """Normalize cache TTL (`5m` or `1h`), clamping `1h` safely on 5m-only routes."""
    if ttl != "1h":
        return "5m"
    combined = f"{provider_name} {model_name}".lower()
    if any(k in combined for k in _FIVE_MIN_ONLY_KEYWORDS):
        return "5m"
    return "1h"


def route_supports_cache_markers(provider_name: str, model_name: str = "") -> bool:
    """Return True when the target route honors Anthropic-style `cache_control` blocks."""
    prov = (provider_name or "").strip().lower()
    if prov == "anthropic":
        return True
    if prov == "openrouter":
        low_m = (model_name or "").strip().lower()
        return "claude" in low_m or "anthropic" in low_m
    return False


def strip_cache_markers(messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None) -> tuple[List[Dict[str, Any]], Optional[List[Dict[str, Any]]]]:
    """Return clean plain-string message copies with all `cache_control` keys stripped."""
    cleaned_msgs: List[Dict[str, Any]] = []
    for raw in messages:
        if not isinstance(raw, dict):
            continue
        m = {k: v for k, v in raw.items() if k not in ("cache_control", "_ayu_micro_trimmed")}
        content = m.get("content")
        if isinstance(content, list):
            parts_text: List[str] = []
            all_text = True
            for part in content:
                if isinstance(part, dict) and part.get("type", "text") == "text":
                    parts_text.append(str(part.get("text") or ""))
                else:
                    all_text = False
                    break
            if all_text:
                m["content"] = "".join(parts_text)
        cleaned_msgs.append(m)

    cleaned_tools: Optional[List[Dict[str, Any]]] = None
    if tools is not None:
        cleaned_tools = []
        for t in tools:
            if isinstance(t, dict):
                tc = dict(t)
                tc.pop("cache_control", None)
                cleaned_tools.append(tc)
    return cleaned_msgs, cleaned_tools


def attach_ephemeral_breakpoints(
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]] = None,
    *,
    provider_name: str = "",
    model_name: str = "",
    ttl: str = "5m",
) -> RequestCacheBundle:
    """
    Create request-local cache-annotated copies for supported providers, or strip cleanly
    to plain-string copies for providers without `cache_control` support.
    """
    base_msgs, base_tools = strip_cache_markers(messages, tools)
    if not base_msgs or not route_supports_cache_markers(provider_name, model_name):
        return RequestCacheBundle(messages=base_msgs, tools=base_tools, applied_breakpoints=0)

    eff_ttl = clamp_cache_ttl(ttl, provider_name=provider_name, model_name=model_name)
    marker: Dict[str, str] = {"type": "ephemeral"}
    if eff_ttl == "1h":
        marker["ttl"] = "1h"

    msgs_out = copy.deepcopy(base_msgs)
    tools_out = copy.deepcopy(base_tools) if base_tools is not None else None
    used = 0
    max_markers = 4

    # 1. Anchor static system prompt prefix
    if msgs_out[0].get("role") == "system" and isinstance(msgs_out[0].get("content"), str) and msgs_out[0]["content"]:
        msgs_out[0]["content"] = [{"type": "text", "text": msgs_out[0]["content"], "cache_control": dict(marker)}]
        used += 1

    # 2. Anchor tool definitions tail on native Anthropic
    if provider_name.lower().strip() == "anthropic" and tools_out:
        tools_out[-1]["cache_control"] = dict(marker)
        used += 1

    # 3. Anchor latest non-system cacheable turns within remaining marker budget
    eligible = [
        i
        for i, m in enumerate(msgs_out)
        if m.get("role") in ("user", "assistant", "tool")
        and isinstance(m.get("content"), str)
        and m["content"] != ""
    ]
    slots = max(0, max_markers - used)
    for idx in eligible[-slots:] if slots > 0 else []:
        msg = msgs_out[idx]
        if msg["role"] == "tool" and provider_name.lower().strip() == "anthropic":
            msg["cache_control"] = dict(marker)
        else:
            msg["content"] = [{"type": "text", "text": msg["content"], "cache_control": dict(marker)}]
        used += 1

    return RequestCacheBundle(messages=msgs_out, tools=tools_out, applied_breakpoints=used)


class CacheBreakpointPlanner:
    """Thin stateful helper tracking cache marker placement across cascade attempts."""

    def __init__(self, ttl: str = "5m") -> None:
        self.ttl = ttl

    def plan_for_provider(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        *,
        provider_name: str,
        model_name: str = "",
    ) -> RequestCacheBundle:
        return attach_ephemeral_breakpoints(
            messages,
            tools,
            provider_name=provider_name,
            model_name=model_name,
            ttl=self.ttl,
        )


__all__ = [
    "CacheBreakpointPlanner",
    "RequestCacheBundle",
    "attach_ephemeral_breakpoints",
    "clamp_cache_ttl",
    "route_supports_cache_markers",
    "strip_cache_markers",
]

