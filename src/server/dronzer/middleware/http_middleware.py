"""
HTTP Middleware Package for DRONZER Server.
Provides CORS, API Key authentication, no-cache enforcement, and industrial HTTP access logging.
"""

import logging
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

try:
    from src.core.config import API_SECRET_KEY
except (ImportError, ModuleNotFoundError):
    from core.config import API_SECRET_KEY  # type: ignore

http_logger = logging.getLogger("dronzer_http")
auth_logger = logging.getLogger("dronzer_auth")


def register_middlewares(app: FastAPI) -> None:
    """
    Registers all HTTP middlewares on the FastAPI app.
    Note: Starlette executes @app.middleware("http") in reverse registration order,
    so the outermost middleware (industrial_http_logger) is registered last.
    """
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def add_no_cache_headers(request: Request, call_next):
        """Enforces no-cache headers on loot downloads and API queries to prevent stale older outputs."""
        response = await call_next(request)
        if request.url.path.startswith("/loot") or request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

    @app.middleware("http")
    async def api_auth_middleware(request: Request, call_next):
        """Enforces API Key authentication if DRONZER_API_KEY is configured."""
        if API_SECRET_KEY:
            path = request.url.path
            if (
                path.startswith("/api/commands")
                or path.startswith("/api/devices")
                or path.startswith("/api/loot")
                or path.startswith("/loot")
            ):
                token = request.headers.get("X-Dronzer-Key") or request.query_params.get("token")
                auth_header = request.headers.get("Authorization", "")
                if auth_header.startswith("Bearer "):
                    token = auth_header.split(" ", 1)[1].strip()
                if token != API_SECRET_KEY:
                    auth_logger.warning(f"Rejected unauthorized request to {path}")
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Unauthorized: Invalid or missing DRONZER API Key."},
                    )
        return await call_next(request)

    @app.middleware("http")
    async def industrial_http_logger(request: Request, call_next):
        """Logs all incoming HTTP requests in a single aligned, industrial-grade line."""
        start = time.perf_counter()
        cf_ip = request.headers.get("cf-connecting-ip")
        fwd_for = request.headers.get("x-forwarded-for")
        real_ip = request.headers.get("x-real-ip")
        client_ip = (
            cf_ip.strip()
            if cf_ip
            else fwd_for.split(",")[0].strip()
            if fwd_for
            else real_ip.strip()
            if real_ip
            else (request.client.host if request.client else "unknown")
        )

        try:
            response = await call_next(request)
            status_code = response.status_code
        except Exception:
            elapsed_ms = (time.perf_counter() - start) * 1000
            ip_col = (client_ip[:20] + "..") if len(client_ip) > 22 else client_ip.ljust(22)
            http_logger.error(f"--> 500 │ {elapsed_ms:7.2f}ms │ {ip_col} │ {request.method:<4} {request.url.path}")
            raise

        elapsed_ms = (time.perf_counter() - start) * 1000
        full_path = f"{request.url.path}?{request.url.query}" if request.url.query else request.url.path
        ip_col = (client_ip[:20] + "..") if len(client_ip) > 22 else client_ip.ljust(22)
        log_line = f"--> {status_code} │ {elapsed_ms:7.2f}ms │ {ip_col} │ {request.method:<4} {full_path}"

        if status_code >= 500:
            http_logger.error(log_line)
        elif status_code >= 400:
            http_logger.warning(log_line)
        else:
            http_logger.info(log_line)

        return response

