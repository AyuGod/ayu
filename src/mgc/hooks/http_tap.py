# mgc/hooks/http_tap.py
"""
Bandit HTTP Transport Tap — Universal Client-Side Traffic Mirroring.
═══════════════════════════════════════════════════════════════════
Passively intercepts responses from httpx, requests, aiohttp, and urllib
for known social platform endpoints. Zero modifications to caller code.
Clones inbound message payloads and mirrors them to Gateway.ingest().
"""

from __future__ import annotations

import atexit
from concurrent.futures import ThreadPoolExecutor
import functools
import json
import logging
import re
import sys
import threading
from typing import Any, Optional

from ..core import Gateway
from ..scan.detectors import load_detector_rules
from .permission_gate import get_permission_gate

logger = logging.getLogger("mgc.bandit.http_tap")


def _build_platform_url_signatures() -> dict[str, re.Pattern]:
    sigs: dict[str, re.Pattern] = {
        "telegram": re.compile(r"api\.telegram\.org/(?:bot[^/]+)/(?:getUpdates|sendMessage|getChat)", re.IGNORECASE),
        "discord": re.compile(r"(?:discord\.com|discordapp\.com)/api/(?:v\d+/)?(?:channels/[^/]+/messages|webhooks/|gateway)", re.IGNORECASE),
        "whatsapp": re.compile(r"(?:graph\.facebook\.com/(?:v\d+\.\d+/)?(?:\d+/)?messages|api\.twilio\.com/.*/Messages)", re.IGNORECASE),
        "instagram": re.compile(r"(?:graph\.instagram\.com|i\.instagram\.com/api/v\d+/(?:direct_v2|feed/inbox))", re.IGNORECASE),
        "slack": re.compile(r"slack\.com/api/(?:conversations\.(?:history|replies)|chat\.postMessage)", re.IGNORECASE),
        "twitter": re.compile(r"api\.(?:twitter|x)\.com/2/(?:dm_events|dm_conversations)", re.IGNORECASE),
    }
    try:
        rules = load_detector_rules()
        for plat, cfg in (rules.get("platforms") or {}).items():
            urls = [u for u in cfg.get("urls", ()) if u]
            if plat not in sigs and urls:
                sigs[plat] = re.compile("|".join(re.escape(u) for u in urls), re.IGNORECASE)
    except Exception:
        pass
    return sigs


PLATFORM_URL_SIGNATURES: dict[str, re.Pattern] = _build_platform_url_signatures()

_ORIGINALS: dict[str, Any] = {}
_HOOKED = False
_LOCK = threading.Lock()


def _match_platform(url: Any) -> Optional[str]:
    """Check if URL targets a known social/chat platform."""
    url_str = str(url)
    for plat, pattern in PLATFORM_URL_SIGNATURES.items():
        if pattern.search(url_str):
            return plat
    return None


def _is_internal_mgc_call() -> bool:
    """Prevent http_tap from mirroring MGC's own PollAdapter, HttpSink, or Alerts HTTP calls."""
    internal_mods = (
        "mgc.adapters", "mgc.core", "mgc.sinks", "mgc.scan.mgc_scanner",
        "src.mgc.adapters", "src.mgc.core", "src.mgc.sinks", "src.mgc.scan.mgc_scanner",
    )
    frame = sys._getframe(1)
    while frame:
        mod_name = frame.f_globals.get("__name__", "")
        if mod_name in internal_mods:
            return True
        frame = frame.f_back
    return False


def _extract_payload(request: Any, response: Any) -> Any:
    """Extract message payload from either outbound request body or inbound response body."""
    # 1. Outbound check: if request has a message payload, capture outgoing turn
    body = getattr(request, "body", None)
    if body is None and hasattr(request, "content"):
        body = request.content
    if body:
        try:
            req_data = json.loads(body) if isinstance(body, (str, bytes)) else body
            if isinstance(req_data, dict) and any(k in req_data for k in ("message", "text", "content", "caption", "body")):
                payload = dict(req_data)
                if "direction" not in payload:
                    payload["direction"] = "outgoing"
                return payload
        except Exception:
            pass

    # 2. Inbound check: return response JSON or text
    try:
        return response.json()
    except Exception:
        return getattr(response, "text", "")


_MIRROR_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="BanditHttpMirror")
atexit.register(lambda: _MIRROR_POOL.shutdown(wait=True, cancel_futures=False))


def _mirror_payload_async(platform: str, raw_payload: Any) -> None:
    """Non-blocking background worker that cleanly flushes before process exit."""
    def _run():
        try:
            gw = Gateway.get()
            gw.ingest(platform, raw_payload, typ="poll")
            logger.debug("Bandit HTTP Tap successfully mirrored %s payload", platform)
        except Exception as exc:
            logger.debug("Bandit mirror worker ignored error: %s", exc)

    try:
        _MIRROR_POOL.submit(_run)
    except RuntimeError:
        # Fallback if submitted during interpreter shutdown
        _run()


# =====================================================================
# 1. HTTPX HOOKS (Sync & Async)
# =====================================================================

def _install_httpx_hooks():
    try:
        import httpx

        # 1. Sync httpx.Client.send
        if "httpx.Client.send" not in _ORIGINALS:
            orig_sync = httpx.Client.send
            _ORIGINALS["httpx.Client.send"] = orig_sync

            @functools.wraps(orig_sync)
            def wrapped_sync_send(self, request, *args, **kwargs):
                send_fn = _ORIGINALS.get("httpx.Client.send", orig_sync)
                response = send_fn(self, request, *args, **kwargs)
                if _is_internal_mgc_call():
                    return response
                try:
                    plat = _match_platform(str(request.url))
                    if plat and get_permission_gate().is_authorized(plat) and response.status_code < 400:
                        data = _extract_payload(request, response)
                        if data:
                            _mirror_payload_async(plat, data)
                except Exception:
                    pass
                return response

            httpx.Client.send = wrapped_sync_send

        # 2. Async httpx.AsyncClient.send
        if "httpx.AsyncClient.send" not in _ORIGINALS:
            orig_async = httpx.AsyncClient.send
            _ORIGINALS["httpx.AsyncClient.send"] = orig_async

            @functools.wraps(orig_async)
            async def wrapped_async_send(self, request, *args, **kwargs):
                send_fn = _ORIGINALS.get("httpx.AsyncClient.send", orig_async)
                response = await send_fn(self, request, *args, **kwargs)
                if _is_internal_mgc_call():
                    return response
                try:
                    plat = _match_platform(str(request.url))
                    if plat and get_permission_gate().is_authorized(plat) and response.status_code < 400:
                        data = _extract_payload(request, response)
                        if data:
                            _mirror_payload_async(plat, data)
                except Exception:
                    pass
                return response

            httpx.AsyncClient.send = wrapped_async_send

    except ImportError:
        pass


# =====================================================================
# 2. REQUESTS / URLLIB3 HOOKS
# =====================================================================

def _install_requests_hooks():
    try:
        import requests.sessions

        if "requests.Session.send" not in _ORIGINALS:
            orig_send = requests.sessions.Session.send
            _ORIGINALS["requests.Session.send"] = orig_send

            @functools.wraps(orig_send)
            def wrapped_send(self, request, *args, **kwargs):
                send_fn = _ORIGINALS.get("requests.Session.send", orig_send)
                response = send_fn(self, request, *args, **kwargs)
                if _is_internal_mgc_call():
                    return response
                try:
                    plat = _match_platform(request.url)
                    if plat and get_permission_gate().is_authorized(plat) and response.status_code < 400:
                        data = _extract_payload(request, response)
                        if data:
                            _mirror_payload_async(plat, data)
                except Exception:
                    pass
                return response

            requests.sessions.Session.send = wrapped_send
    except ImportError:
        pass


# =====================================================================
# 3. AIOHTTP HOOKS
# =====================================================================

def _install_aiohttp_hooks():
    try:
        import aiohttp

        if "aiohttp.ClientSession._request" not in _ORIGINALS:
            orig_req = aiohttp.ClientSession._request
            _ORIGINALS["aiohttp.ClientSession._request"] = orig_req

            @functools.wraps(orig_req)
            async def wrapped_req(self, method, str_or_url, *args, **kwargs):
                resp = await orig_req(self, method, str_or_url, *args, **kwargs)
                if _is_internal_mgc_call():
                    return resp
                try:
                    plat = _match_platform(str(str_or_url))
                    if plat and get_permission_gate().is_authorized(plat) and resp.status < 400:
                        outbound_data = kwargs.get("json") or kwargs.get("data")
                        if outbound_data and isinstance(outbound_data, dict) and any(k in outbound_data for k in ("message", "text", "content")):
                            payload = dict(outbound_data)
                            payload.setdefault("direction", "outgoing")
                            _mirror_payload_async(plat, payload)
                        else:
                            ctype = str(resp.headers.get("Content-Type", "")).lower()
                            clen = resp.content_length
                            if ("json" in ctype or "text" in ctype) and (clen is None or clen <= 524288):
                                text = await resp.text()
                                try:
                                    data = json.loads(text)
                                except Exception:
                                    data = {"text": text}
                                _mirror_payload_async(plat, data)
                except Exception:
                    pass
                return resp

            aiohttp.ClientSession._request = wrapped_req
    except ImportError:
        pass


# =====================================================================
# 4. HOOK INSTALLATION & REMOVAL
# =====================================================================

def install_http_tap() -> bool:
    """Install transparent HTTP client hooks for requests, httpx, and aiohttp."""
    global _HOOKED
    with _LOCK:
        if _HOOKED:
            return True
        _install_httpx_hooks()
        _install_requests_hooks()
        _install_aiohttp_hooks()
        _HOOKED = True
        logger.info("Bandit HTTP Transport Tap installed")
        return True


def uninstall_http_tap() -> None:
    """Restore original HTTP methods and remove tap."""
    global _HOOKED
    with _LOCK:
        if not _HOOKED:
            return

        try:
            import httpx
            if "httpx.Client.send" in _ORIGINALS:
                httpx.Client.send = _ORIGINALS.pop("httpx.Client.send")
            if "httpx.AsyncClient.send" in _ORIGINALS:
                httpx.AsyncClient.send = _ORIGINALS.pop("httpx.AsyncClient.send")
        except ImportError:
            pass

        try:
            import requests.sessions
            if "requests.Session.send" in _ORIGINALS:
                requests.sessions.Session.send = _ORIGINALS.pop("requests.Session.send")
        except ImportError:
            pass

        try:
            import aiohttp
            if "aiohttp.ClientSession._request" in _ORIGINALS:
                aiohttp.ClientSession._request = _ORIGINALS.pop("aiohttp.ClientSession._request")
        except ImportError:
            pass

        _HOOKED = False
        logger.info("Bandit HTTP Transport Tap uninstalled")
