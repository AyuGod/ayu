"""
On-Demand Environment & Provider Configuration Tool (env_config_tool.py).

Hermes / OpenClaw-style unified tool (`configure_env`) allowing AYU or DevAgent
to configure any LLM provider (Cloudflare AI Gateway, Gemini, OpenRouter, Groq,
OpenAI, DeepSeek, Anthropic, etc.) or modify any `.env` variable on demand,
refreshing in-memory provider singletons and circuit breakers immediately.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT
from providers.base import read_env_var
from tools.registry.registry import registry

logger = logging.getLogger("AYU.Tools.EnvConfig")

_SECRET_KEY_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASS|AUTH|CREDENTIAL)", re.IGNORECASE)

# Canonical env var mapping for all catalog providers
_PROVIDER_ENV_SPECS: dict[str, dict[str, str]] = {
    "cloudflare": {
        "key_var": "CLOUDFLARE_API_KEY",
        "model_var": "CLOUDFLARE_AI_GATEWAY_MODEL",
        "url_var": "CLOUDFLARE_AI_GATEWAY_URL",
        "account_var": "CLOUDFLARE_ACCOUNT_ID",
        "gateway_var": "CLOUDFLARE_GATEWAY_ID",
    },
    "gemini_main": {"key_var": "GEMINI_API_KEY_MAIN", "model_var": "GEMINI_LIVE_MODEL"},
    "gemini": {"key_var": "GEMINI_API_KEY", "model_var": "GEMINI_MODEL"},
    "openrouter": {"key_var": "OPENROUTER_API_KEY", "model_var": "OPENROUTER_MODEL"},
    "groq": {"key_var": "GROQ_API_KEY"},
    "openai": {"key_var": "OPENAI_API_KEY"},
    "deepseek": {"key_var": "DEEPSEEK_API_KEY"},
    "edenai": {"key_var": "EDENAI_API_KEY"},
    "anthropic": {"key_var": "ANTHROPIC_API_KEY"},
    "mistral": {"key_var": "MISTRAL_API_KEY"},
    "together": {"key_var": "TOGETHER_API_KEY"},
    "xai": {"key_var": "XAI_API_KEY"},
    "perplexity": {"key_var": "PERPLEXITY_API_KEY"},
    "cohere": {"key_var": "COHERE_API_KEY"},
    "ollama": {"key_var": "OLLAMA_BASE_URL", "url_var": "OLLAMA_BASE_URL"},
}


def _mask_value(key: str, val: str) -> str:
    """Mask secret values for safe chat/log output."""
    if not val:
        return ""
    if _SECRET_KEY_RE.search(key):
        if len(val) <= 8:
            return "*" * len(val)
        return f"{val[:4]}...{val[-4:]}"
    return val


def _resolve_env_path(context: dict[str, Any] | None = None) -> Path:
    ctx = context or {}
    explicit = ctx.get("env_path")
    if explicit:
        return Path(explicit)
    ws = ctx.get("workspace_root")
    if ws:
        cand = Path(ws) / ".env"
        if cand.is_file():
            return cand
    return PROJECT_ROOT / ".env"


def _read_env_dict(env_path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not env_path.is_file():
        return out
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _upsert_env_file(env_path: Path, updates: dict[str, str | None]) -> None:
    """Set (or remove when value is None) keys in `.env` while preserving comments/order."""
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.is_file() else []
    remaining = dict(updates)
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                val = remaining.pop(key)
                if val is not None:
                    new_lines.append(f"{key}={val}")
                continue
        new_lines.append(line)

    for key, val in remaining.items():
        if val is not None:
            new_lines.append(f"{key}={val}")

    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass


def _apply_updates(env_path: Path, updates: dict[str, str | None]) -> None:
    _upsert_env_file(env_path, updates)
    for key, val in updates.items():
        if val is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = val


def _refresh_provider_runtime(provider_name: str | None = None) -> None:
    """Clear cached provider singleton(s) and reset circuit breaker state."""
    import providers.catalog as cat
    from providers.circuit_breaker import get_circuit_breaker

    breaker = get_circuit_breaker()
    if provider_name:
        clean = provider_name.lower().strip()
        cat._INSTANTIATED_PROVIDERS.pop(clean, None)
        breaker.reset(clean)
    else:
        cat._INSTANTIATED_PROVIDERS.clear()
        for name in cat.list_catalog_provider_names():
            breaker.reset(name)


async def execute_configure_env(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Configure an LLM provider or modify `.env` keys on demand."""
    env_path = _resolve_env_path(context)
    action = str(args.get("action") or "").strip().lower()
    provider_raw = str(args.get("provider") or "").strip().lower()

    if not action:
        action = "configure_provider" if provider_raw else "list"

    if action == "list":
        from providers.catalog import get_catalog_provider, list_catalog_provider_names

        env_map = _read_env_dict(env_path)
        masked_env = {k: _mask_value(k, v) for k, v in env_map.items()}
        providers_status = {}
        for pname in list_catalog_provider_names():
            p = get_catalog_provider(pname)
            providers_status[pname] = bool(p and p.is_configured())
        lines = ["Configured Providers:"] + [
            f"  - {k}: {'READY' if v else 'not configured'}"
            for k, v in providers_status.items()
        ]
        lines.append(f"\n.env Keys ({len(masked_env)}):")
        for k, v in masked_env.items():
            lines.append(f"  {k}={v}")
        return {
            "success": True,
            "providers": providers_status,
            "env_keys": masked_env,
            "output": "\n".join(lines),
        }

    if action == "get":
        key = str(args.get("key") or "").strip()
        if not key:
            return {"success": False, "error": "'key' is required for action='get'."}
        val = read_env_var(key, "") or _read_env_dict(env_path).get(key, "")
        masked = _mask_value(key, val)
        return {
            "success": True,
            "key": key,
            "is_set": bool(val),
            "value_masked": masked,
            "output": f"{key}={masked}" if val else f"{key} is not set.",
        }

    if action == "unset":
        key = str(args.get("key") or "").strip()
        if not key:
            return {"success": False, "error": "'key' is required for action='unset'."}
        env_map = _read_env_dict(env_path)
        if key not in env_map and key not in os.environ:
            return {
                "success": False,
                "key": key,
                "error": f"Key '{key}' is not set in {env_path.name} or os.environ; nothing removed.",
            }
        _apply_updates(env_path, {key: None})
        _refresh_provider_runtime()
        return {"success": True, "removed": key, "output": f"Removed {key} from {env_path.name} and os.environ."}

    if action == "set":
        updates: dict[str, str | None] = {}
        entries = args.get("entries")
        if isinstance(entries, dict):
            for k, v in entries.items():
                if str(k).strip():
                    updates[str(k).strip()] = "" if v is None else str(v)
        key = str(args.get("key") or "").strip()
        if key:
            updates[key] = "" if args.get("value") is None else str(args.get("value"))
        if not updates:
            return {"success": False, "error": "Provide 'key'+'value' or 'entries' dict for action='set'."}

        _apply_updates(env_path, updates)
        _refresh_provider_runtime()
        summary = ", ".join(f"{k}={_mask_value(k, v or '')}" for k, v in updates.items())
        return {
            "success": True,
            "updated": list(updates.keys()),
            "output": f"Updated {env_path.name} & live env: {summary}",
        }

    if action == "configure_provider":
        if not provider_raw or provider_raw not in _PROVIDER_ENV_SPECS:
            valid = ", ".join(sorted(_PROVIDER_ENV_SPECS.keys()))
            return {"success": False, "error": f"Unknown provider '{provider_raw}'. Valid: {valid}"}

        spec = _PROVIDER_ENV_SPECS[provider_raw]
        updates: dict[str, str | None] = {}

        token = str(args.get("api_key") or args.get("token") or args.get("value") or "").strip()
        if token:
            updates[spec["key_var"]] = token
            if provider_raw == "cloudflare":
                updates["CLOUDFLARE_AI_GATEWAY_TOKEN"] = token

        if args.get("model") and "model_var" in spec:
            updates[spec["model_var"]] = str(args["model"]).strip()
        if args.get("base_url") and "url_var" in spec:
            updates[spec["url_var"]] = str(args["base_url"]).strip()
        if args.get("account_id") and "account_var" in spec:
            updates[spec["account_var"]] = str(args["account_id"]).strip()
        if args.get("gateway_id") and "gateway_var" in spec:
            updates[spec["gateway_var"]] = str(args["gateway_id"]).strip()

        if str(args.get("priority") or "").strip().lower() == "first":
            from routers.llm_router import get_provider_registry

            order = get_provider_registry().get_configured_order()
            if provider_raw in order:
                order.remove(provider_raw)
            order.insert(0, provider_raw)
            updates["LLM_PROVIDER_ORDER"] = ",".join(order)

        if updates:
            _apply_updates(env_path, updates)
        _refresh_provider_runtime(provider_raw)

        from providers.catalog import get_catalog_provider

        prov = get_catalog_provider(provider_raw)
        auto_note = ""
        if provider_raw == "cloudflare" and prov is not None and hasattr(prov, "auto_configure"):
            auto_res = prov.auto_configure(token=token or None, persist_env=True, env_path=env_path)
            if auto_res.get("success"):
                auto_note = f" Auto-configured gateway: {auto_res.get('base_url')}."
            elif not prov.is_configured():
                auto_note = f" Note: {auto_res.get('error', '')}"

        configured = bool(prov and prov.is_configured())
        health_msg = ""
        if configured and args.get("verify", True) and prov is not None:
            try:
                health = await prov.check_health()
                health_msg = f" Health: {'OK' if health.is_healthy else 'WARN'} ({health.message})."
            except Exception as exc:
                health_msg = f" Health check notice: {str(exc)[:100]}."

        return {
            "success": True,
            "provider": provider_raw,
            "configured": configured,
            "updated": list(updates.keys()),
            "output": (
                f"Provider '{provider_raw}' updated (configured={configured})."
                f"{auto_note}{health_msg}"
            ),
        }

    return {
        "success": False,
        "error": f"Unknown action '{action}'. Use 'configure_provider', 'set', 'get', 'list', or 'unset'.",
    }


_CONFIGURE_ENV_SCHEMA: dict[str, Any] = {
    "name": "configure_env",
    "description": (
        "Configure any LLM provider (cloudflare, gemini, openrouter, groq, openai, deepseek, "
        "anthropic, mistral, together, xai, perplexity, cohere, edenai, ollama) or modify an "
        "actual `.env` key/value when explicitly requested by the user. Persists changes to `.env`, "
        "updates `os.environ` live, auto-discovers Cloudflare AI Gateway IDs when possible, resets "
        "circuit breakers, and optionally verifies provider health. "
        "NEVER call this tool for vocal tone, mood, sarcasm, persona, or conversational behavior adjustments."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["configure_provider", "set", "get", "list", "unset"],
                "description": "Operation: 'configure_provider' (setup provider key/model/priority), 'set' (set .env key), 'get' (read masked value), 'list' (show all providers & .env keys), 'unset' (remove key).",
            },
            "provider": {
                "type": "string",
                "description": "Provider name for 'configure_provider' (e.g. 'cloudflare', 'groq', 'openai', 'gemini', 'openrouter', 'anthropic', 'deepseek').",
            },
            "api_key": {
                "type": "string",
                "description": "API key or token for the provider.",
            },
            "model": {
                "type": "string",
                "description": "Optional preferred default model for the provider.",
            },
            "account_id": {
                "type": "string",
                "description": "Optional account ID (e.g. Cloudflare Account ID).",
            },
            "gateway_id": {
                "type": "string",
                "description": "Optional gateway ID (e.g. Cloudflare AI Gateway ID).",
            },
            "base_url": {
                "type": "string",
                "description": "Optional custom base URL.",
            },
            "priority": {
                "type": "string",
                "enum": ["first", "default"],
                "description": "Set to 'first' to move this provider to the top of LLM_PROVIDER_ORDER.",
            },
            "verify": {
                "type": "boolean",
                "description": "Run a live health check after configuring (default: true).",
            },
            "key": {
                "type": "string",
                "description": "Environment variable name for 'set', 'get', or 'unset'.",
            },
            "value": {
                "type": "string",
                "description": "Environment variable value for 'set'.",
            },
            "entries": {
                "type": "object",
                "description": "Optional dictionary of multiple key-value pairs for 'set'.",
            },
        },
        "required": [],
    },
    "behavior": "NON_BLOCKING",
    "scope": "voice",
    "tier": "primary_native",
    "mcp_mirror": None,
}

registry.register(
    "configure_env",
    schema=_CONFIGURE_ENV_SCHEMA,
    handler=execute_configure_env,
    scope="voice",
    toolset="config",
    source="voice",
)

__all__ = ["execute_configure_env"]

