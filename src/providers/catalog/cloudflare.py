"""
Cloudflare AI Gateway Provider Adapter (cloudflare.py).

Routes OpenAI-compatible chat completions through Cloudflare AI Gateway's
Unified Compat endpoint (`/v1/{account_id}/{gateway_id}/compat`) or a custom
`CLOUDFLARE_AI_GATEWAY_URL`, using `CLOUDFLARE_API_KEY` (and optional
`CLOUDFLARE_AI_GATEWAY_TOKEN` / `cf-aig-authorization`).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from providers.base import OpenAICompatibleProvider, read_env_var

logger = logging.getLogger("AYU.Providers.Cloudflare")

_DEFAULT_CF_MODELS: List[str] = [
    "workers-ai/@cf/meta/llama-3.3-70b-instruct-fp8-fast",
    "workers-ai/@cf/qwen/qwen2.5-coder-32b-instruct",
    "workers-ai/@cf/moonshotai/kimi-k2.6",
]

_ESCALATION_CF_MODELS: List[str] = [
    "workers-ai/@cf/moonshotai/kimi-k2.6",
    "workers-ai/@cf/meta/llama-3.3-70b-instruct-fp8-fast",
]


def _resolve_gateway_url() -> str:
    """Resolve Cloudflare AI Gateway OpenAI-compatible base URL from env."""
    explicit_url = read_env_var("CLOUDFLARE_AI_GATEWAY_URL", "").strip()
    if explicit_url:
        return explicit_url.rstrip("/")

    account_id = read_env_var("CLOUDFLARE_ACCOUNT_ID", "").strip()
    gateway_id = read_env_var("CLOUDFLARE_GATEWAY_ID", "").strip()
    if account_id and gateway_id:
        return f"https://gateway.ai.cloudflare.com/v1/{account_id}/{gateway_id}/compat"
    if account_id:
        return f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"
    return ""


def discover_cloudflare_gateway(
    token: str,
    *,
    account_id: Optional[str] = None,
    timeout: float = 8.0,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Query Cloudflare REST API with `token` to discover `(account_id, gateway_id, error)`.

    Requires `Account:Read` to list accounts and `AI Gateway:Read` to list gateways.
    If an account_id is known (or discovered) and gateway listing returns empty or 403,
    falls back to `'default'` (auto-created by Cloudflare on first request).
    """
    clean_tok = (token or "").strip()
    if not clean_tok:
        return None, None, "Missing Cloudflare API token."

    headers = {"Authorization": f"Bearer {clean_tok}"}
    resolved_acct = (account_id or "").strip() or None

    if not resolved_acct:
        try:
            resp = requests.get(
                "https://api.cloudflare.com/client/v4/accounts",
                headers=headers,
                timeout=timeout,
            )
            data = resp.json() if resp.content else {}
            accounts = data.get("result") or []
            if resp.status_code == 200 and data.get("success") and accounts:
                resolved_acct = str(accounts[0].get("id") or "").strip() or None
            if not resolved_acct:
                return (
                    None,
                    None,
                    "Token cannot list accounts (0 accounts returned; needs Account:Read permission or explicit CLOUDFLARE_ACCOUNT_ID).",
                )
        except Exception as exc:
            return None, None, f"Account discovery failed: {exc}"

    resolved_gw: Optional[str] = None
    try:
        gw_resp = requests.get(
            f"https://api.cloudflare.com/client/v4/accounts/{resolved_acct}/ai-gateway/gateways",
            headers=headers,
            timeout=timeout,
        )
        gw_data = gw_resp.json() if gw_resp.content else {}
        gateways = gw_data.get("result") or []
        if gw_resp.status_code == 200 and gw_data.get("success") and gateways:
            ids = [str(g.get("id") or "").strip() for g in gateways if g.get("id")]
            resolved_gw = "default" if "default" in ids else (ids[0] if ids else "default")
        else:
            resolved_gw = "default"
    except Exception:
        resolved_gw = "default"

    return resolved_acct, resolved_gw, None


def _upsert_env_vars(env_path: Path, updates: Dict[str, str]) -> None:
    """Update or append key=value pairs in a .env file without clobbering other entries."""
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.is_file() else []
    remaining = dict(updates)
    new_lines: List[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                new_lines.append(f"{key}={remaining.pop(key)}")
                continue
        new_lines.append(line)
    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


class CloudflareProvider(OpenAICompatibleProvider):
    """Cloudflare AI Gateway OpenAI-compatible inference provider."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        default_models: Optional[List[str]] = None,
        escalation_models: Optional[List[str]] = None,
    ) -> None:
        resolved_url = (base_url or _resolve_gateway_url()).rstrip("/")
        models = list(default_models or _DEFAULT_CF_MODELS)
        env_model = read_env_var("CLOUDFLARE_AI_GATEWAY_MODEL", "").strip()
        if env_model:
            if env_model in models:
                models.remove(env_model)
            models.insert(0, env_model)

        esc = list(escalation_models or _ESCALATION_CF_MODELS)

        headers: Dict[str, str] = {}
        gw_token = (
            read_env_var("CLOUDFLARE_AI_GATEWAY_TOKEN", "").strip()
            or read_env_var("CF_AIG_TOKEN", "").strip()
        )
        if gw_token:
            headers["cf-aig-authorization"] = f"Bearer {gw_token}"

        self._auto_attempted: bool = False
        super().__init__(
            name="cloudflare",
            base_url=resolved_url,
            api_key_env_var="CLOUDFLARE_API_KEY",
            default_models=models,
            escalation_models=esc,
            default_headers=headers,
        )

    def get_api_key(self) -> Optional[str]:
        """Return CLOUDFLARE_API_KEY or fallback gateway token."""
        key = super().get_api_key()
        if key:
            return key
        gw_token = (
            read_env_var("CLOUDFLARE_AI_GATEWAY_TOKEN", "").strip()
            or read_env_var("CF_AIG_TOKEN", "").strip()
        )
        return gw_token or None

    def auto_configure(
        self,
        *,
        token: Optional[str] = None,
        persist_env: bool = False,
        env_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Auto-discover account_id & gateway_id from token and configure this provider."""
        self._auto_attempted = True
        tok = (token or self.get_api_key() or "").strip()
        if not tok:
            return {"success": False, "error": "No Cloudflare API token configured."}

        acct = read_env_var("CLOUDFLARE_ACCOUNT_ID", "").strip() or None
        gw = read_env_var("CLOUDFLARE_GATEWAY_ID", "").strip() or None

        if not acct or not gw:
            disc_acct, disc_gw, err = discover_cloudflare_gateway(tok, account_id=acct)
            if err:
                logger.debug("[Cloudflare] Auto-configure skipped: %s", err)
                return {"success": False, "error": err}
            acct = acct or disc_acct
            gw = gw or disc_gw or "default"

        if not acct:
            return {"success": False, "error": "Could not determine CLOUDFLARE_ACCOUNT_ID."}

        os.environ["CLOUDFLARE_ACCOUNT_ID"] = acct
        os.environ["CLOUDFLARE_GATEWAY_ID"] = gw or "default"
        self.base_url = f"https://gateway.ai.cloudflare.com/v1/{acct}/{gw or 'default'}/compat"
        self._client = None

        if persist_env:
            from core.config import PROJECT_ROOT

            target_env = env_path or (PROJECT_ROOT / ".env")
            _upsert_env_vars(
                target_env,
                {
                    "CLOUDFLARE_ACCOUNT_ID": acct,
                    "CLOUDFLARE_GATEWAY_ID": gw or "default",
                },
            )

        return {
            "success": True,
            "account_id": acct,
            "gateway_id": gw or "default",
            "base_url": self.base_url,
        }

    def is_configured(self) -> bool:
        """Require both an API token and a resolved gateway/account endpoint."""
        if not self.get_api_key():
            return False
        if not self.base_url:
            self.base_url = _resolve_gateway_url()
        if not self.base_url and not self._auto_attempted:
            self.auto_configure(persist_env=False)
        return bool(self.base_url)

    @staticmethod
    def _normalize_messages(messages: List[Dict[str, object]]) -> List[Dict[str, object]]:
        """Ensure every message has a string `content` (Cloudflare rejects null/array)."""
        out: List[Dict[str, object]] = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            copy_msg = dict(msg)
            content = copy_msg.get("content")
            if content is None:
                copy_msg["content"] = ""
            elif isinstance(content, list):
                parts = [
                    str(item.get("text", "")) if isinstance(item, dict) else str(item)
                    for item in content
                ]
                copy_msg["content"] = "\n".join(p for p in parts if p)
            out.append(copy_msg)
        return out

    async def complete(
        self,
        messages: List[Dict[str, object]],
        tools=None,
        model: Optional[str] = None,
        max_tokens: int = 1000,
        temperature: float = 0.2,
        **kwargs,
    ):
        return await super().complete(
            messages=self._normalize_messages(messages),
            tools=tools,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            **kwargs,
        )


def auto_configure_cloudflare(
    token: Optional[str] = None,
    *,
    persist_env: bool = True,
    env_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Convenience entrypoint to auto-discover and persist Cloudflare AI Gateway settings."""
    return CloudflareProvider().auto_configure(
        token=token,
        persist_env=persist_env,
        env_path=env_path,
    )


__all__ = [
    "CloudflareProvider",
    "auto_configure_cloudflare",
    "discover_cloudflare_gateway",
]

