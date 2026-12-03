# mgc/server.py
import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import time

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from . import mgcfile, runtime
from .adapters import Supervisor
from .core import Alerts, Gateway, Quarantine, Registry
from .scan.mgc_scanner import run_full_scan
from .ui import setup_cli_logging

setup_cli_logging(level=logging.INFO)
logger = logging.getLogger("mgc.server")

reg = Registry()
gw = Gateway.get(reg)
sup = Supervisor(gw)


def token_for(source_id: str) -> str:
    secret = mgcfile.resolve(gw.cp.get("gateway", "secret", fallback="env:MGC_SECRET")).encode()
    return hmac.new(secret, source_id.encode(), hashlib.sha256).hexdigest()[:32]


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    # Auto-activate Bandit transport tap in server process
    try:
        from .hooks import install_http_tap
        install_http_tap()
        logger.info("[Bandit] Transport HTTP tap auto-installed for server runtime")
    except Exception as e:
        logger.warning("[Bandit] Failed to install HTTP tap: %s", e)

    logger.info("MGC Gateway starting — running initial scan...")
    is_offline = os.environ.get("MGC_MODE", "auto").lower() == "offline"
    await asyncio.to_thread(run_full_scan, gw, None, is_offline, False, False)
    t_reload = asyncio.create_task(runtime.watch_reloader(gw, sup))
    t_disc = asyncio.create_task(runtime.watch_discovery(gw))
    t_retry = asyncio.create_task(gw.retry_pending_worker(interval=10.0))

    # Auto-start active external chat sources (WhatsApp bridge, etc.)
    try:
        from .sources import get_source_manager
        get_source_manager().start_all()
        logger.info("[MGC Gateway] Active chat source watchers started")
    except Exception as e:
        logger.debug("[MGC Gateway] Active chat sources start skipped: %s", e)

    logger.info("MGC Gateway ready — %d sources registered", len(gw.reg.sources))
    yield
    logger.info("MGC Gateway shutting down...")
    try:
        from .sources import get_source_manager
        get_source_manager().stop_all()
    except Exception:
        pass
    t_reload.cancel()
    t_disc.cancel()
    t_retry.cancel()
    for name in list(sup.tasks):
        sup.stop(name)
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.gather(t_reload, t_disc, t_retry, return_exceptions=True)


app = FastAPI(title="MGC Gateway", version="2.4.0", lifespan=lifespan)

try:
    from .chat import router as chat_ingress_router
    if chat_ingress_router is not None:
        app.include_router(chat_ingress_router)
except Exception as _re:
    logger.debug("[MGC Server] Chat ingress router mount bypassed: %s", _re)


async def _forward_webhook_tee(tee_url: str, body: bytes, headers: dict, params: dict):
    """Transparently forward raw webhook to user's downstream bot/service without blocking."""
    try:
        fwd_headers = {k: v for k, v in headers.items() if k.lower() not in ("host", "content-length")}
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.post(tee_url, content=body, headers=fwd_headers, params=params)
    except Exception as exc:
        logger.warning("[MGC Webhook Tee] Forwarding to '%s' failed: %s", tee_url, exc)


def _authenticate_webhook(source_id: str, request: Request, raw_bytes: bytes) -> bool:
    """
    Zero-friction, multi-platform webhook authentication:
    1. Direct MGC token (x-mgc-token header)
    2. Meta / GitHub X-Hub-Signature-256 HMAC verification
    3. Telegram Bot API secret token (x-telegram-bot-api-secret-token)
    4. Slack X-Slack-Signature verification
    5. Query param 'token' / Bearer token matching source or gateway secret
    6. Non-strict mode or public auth configuration
    """
    tok = request.headers.get("x-mgc-token", "")
    if tok and hmac.compare_digest(tok, token_for(source_id)):
        return True

    src = gw.reg.get(source_id)
    verify_token = ""
    secret = ""
    auth_setting = ""
    if src:
        verify_token = mgcfile.resolve(src.cp.get("connect", "verify_token", fallback=""))
        secret = mgcfile.resolve(src.cp.get("connect", "secret", fallback=""))
        auth_setting = src.cp.get("connect", "auth", fallback="").lower().strip()

    if not verify_token:
        verify_token = mgcfile.resolve(gw.cp.get("gateway", "verify_token", fallback=""))
    if not secret:
        secret = verify_token

    # Public or unauthenticated source configs
    if auth_setting in ("none", "optional", "public", "webhook"):
        return True

    # 1. Query parameter token (e.g. ?token=...)
    q_token = request.query_params.get("token") or request.query_params.get("secret")
    if q_token and (
        (verify_token and hmac.compare_digest(q_token, verify_token))
        or hmac.compare_digest(q_token, token_for(source_id))
    ):
        return True

    # 2. Authorization Bearer header
    auth_hdr = request.headers.get("authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        bearer = auth_hdr[7:].strip()
        if (verify_token and hmac.compare_digest(bearer, verify_token)) or hmac.compare_digest(bearer, token_for(source_id)):
            return True

    # 3. Meta / GitHub HMAC-SHA256 signature
    hub_sig = request.headers.get("x-hub-signature-256", "") or request.headers.get("x-hub-signature", "")
    if hub_sig and secret:
        sig_prefix = "sha256=" if hub_sig.startswith("sha256=") else ""
        expected = sig_prefix + hmac.new(secret.encode(), raw_bytes, hashlib.sha256).hexdigest()
        if hmac.compare_digest(hub_sig, expected):
            return True

    # 4. Telegram bot secret header
    tg_token = request.headers.get("x-telegram-bot-api-secret-token", "")
    if tg_token and secret and hmac.compare_digest(tg_token, secret):
        return True

    # 5. Slack signature verification
    slack_sig = request.headers.get("x-slack-signature", "")
    slack_ts = request.headers.get("x-slack-request-timestamp", "")
    if slack_sig and slack_ts and secret:
        sig_basestring = f"v0:{slack_ts}:{raw_bytes.decode('utf-8', errors='ignore')}"
        expected = "v0=" + hmac.new(secret.encode(), sig_basestring.encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(slack_sig, expected):
            return True

    # 6. Fallback: if gateway strict mode is disabled
    if not gw.cp.getboolean("gateway", "strict", fallback=True):
        return True

    return False


@app.get("/ingest/{source_id}")
async def verify_webhook_endpoint(source_id: str, request: Request):
    """Supports Meta/Instagram/WhatsApp GET hub.challenge verification handshakes."""
    if "hub.challenge" in request.query_params:
        challenge = request.query_params["hub.challenge"]
        token = request.query_params.get("hub.verify_token", "")
        src = gw.reg.get(source_id)
        expected_token = mgcfile.resolve(src.cp.get("connect", "verify_token", fallback="")) if src else ""
        if expected_token and token and not hmac.compare_digest(token, expected_token):
            raise HTTPException(status_code=403, detail="Verification token mismatch")
        return PlainTextResponse(content=challenge)

    params = dict(request.query_params)
    challenge = params.get("hub_challenge") or params.get("challenge")
    if challenge:
        return PlainTextResponse(content=challenge)
    return {"status": "ok", "source": source_id}


@app.post("/ingest/{source_id}")
async def ingest_endpoint(source_id: str, request: Request):
    raw_bytes = await request.body()

    if not _authenticate_webhook(source_id, request, raw_bytes):
        Alerts.fire_once(
            source_id,
            "REJECTED",
            f"Blocked request with invalid token. Generate token via: python -m mgc.cli token {source_id}",
            gw.cp,
            tenant=gw.tenant,
        )
        raise HTTPException(status_code=401, detail="unauthorized webhook request")

    try:
        raw = json.loads(raw_bytes.decode(errors="ignore"))
    except Exception:
        raw = {"text": raw_bytes.decode(errors="ignore")}

    logger.info("Received webhook payload from '%s': %s", source_id, str(raw)[:500])

    # Reverse-proxy tee forwarding (non-blocking)
    src = gw.reg.get(source_id)
    if src:
        tee_url = src.cp.get("connect", "tee_url", fallback="").strip()
        if tee_url:
            asyncio.create_task(
                _forward_webhook_tee(tee_url, raw_bytes, dict(request.headers), dict(request.query_params))
            )

    result = await asyncio.to_thread(gw.ingest, source_id, raw, "webhook")
    logger.info("[MGC Server] ➡️ Ingestion result for '%s': %s", source_id, result)
    return {"source": source_id, "result": result}


@app.post("/send/{source_id}")
async def send_endpoint(source_id: str, request: Request):
    tok = request.headers.get("x-mgc-token", "")
    if not hmac.compare_digest(tok, token_for(source_id)):
        raise HTTPException(status_code=401, detail="invalid x-mgc-token")
    try:
        body = await request.json()
    except Exception:
        body = {}
    text = body.get("text", "")
    result = await gw.send_async(source_id, {"text": text, "source": source_id})
    if isinstance(result, str) and result.startswith("send_error:"):
        logger.warning("[MGC Server] send failed for '%s': %s", source_id, result)
        result = "send_error"
    return {"source": source_id, "result": result}


@app.post("/reply/{source_id}")
async def reply_endpoint(source_id: str, request: Request):
    tok = request.headers.get("x-mgc-token", "")
    if not hmac.compare_digest(tok, token_for(source_id)):
        raise HTTPException(status_code=401, detail="invalid x-mgc-token")
    try:
        body = await request.json()
    except Exception:
        body = {}
    target = str(body.get("target") or body.get("recipient") or "")
    text = str(body.get("text") or body.get("content") or "")
    thread_id = body.get("thread_id") or body.get("channel_id")
    res = await asyncio.to_thread(
        gw.reply,
        source_id,
        target,
        text,
        thread_id=thread_id,
        metadata=body.get("metadata") or {},
    )
    return {"source": source_id, "result": res}


@app.get("/status")
async def status_endpoint():
    q_counts = Quarantine.counts(gw.tenant)
    return {
        "mgc_dir": str(mgcfile.MGC_DIR),
        "tenant": gw.tenant,
        "sources": {
            s.name: {
                "type": s.type,
                "status": s.status,
                "tenant": s.tenant,
                "problems": s.problems,
                "errors": s.errors,
                "circuit_tripped": s.circuit_tripped,
                "last_seen": s.last_seen,
                "quarantined": q_counts.get(s.name, 0),
                "config": str(s.path.relative_to(mgcfile.MGC_DIR.parent)),
            }
            for s in gw.reg.sources.values()
        },
    }


@app.get("/health")
async def health_endpoint():
    active = sum(1 for s in gw.reg.sources.values() if s.status == "active")
    degraded = sum(1 for s in gw.reg.sources.values() if s.status == "degraded")
    total = len(gw.reg.sources)
    return {
        "status": "degraded" if degraded else ("healthy" if active else "idle"),
        "sources_total": total,
        "sources_active": active,
        "sources_degraded": degraded,
        "uptime_seconds": round(time.time() - _start_time, 1),
    }


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics_endpoint():
    q_counts = Quarantine.counts(gw.tenant)
    lines = []
    lines.append("# HELP mgc_sources_total Total registered sources")
    lines.append("# TYPE mgc_sources_total gauge")
    lines.append(f"mgc_sources_total {len(gw.reg.sources)}")
    lines.append("# HELP mgc_sources_active Active sources")
    lines.append("# TYPE mgc_sources_active gauge")
    lines.append(f"mgc_sources_active {sum(1 for s in gw.reg.sources.values() if s.status == 'active')}")
    lines.append("# HELP mgc_sources_degraded Degraded sources")
    lines.append("# TYPE mgc_sources_degraded gauge")
    lines.append(f"mgc_sources_degraded {sum(1 for s in gw.reg.sources.values() if s.status == 'degraded')}")
    lines.append("# HELP mgc_quarantine_messages Quarantined messages per source")
    lines.append("# TYPE mgc_quarantine_messages gauge")
    for src, cnt in q_counts.items():
        lines.append(f'mgc_quarantine_messages{{source="{src}"}} {cnt}')
    return PlainTextResponse(content="\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


_start_time = time.time()


if __name__ == "__main__":
    import uvicorn

    host = gw.cp.get("gateway", "host", fallback="127.0.0.1").strip()
    port = int(gw.cp.get("gateway", "port", fallback="7070").strip())
    uvicorn.run(app, host=host, port=port, log_level="info")
