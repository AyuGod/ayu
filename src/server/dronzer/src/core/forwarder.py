"""
HTTP Forwarder Service for DRONZER C2.
Sends structured POST requests to a target server/webhook for every command output.
"""

import time
import logging
from typing import Optional, List
import httpx

try:
    from src.core.config import DEFAULT_TARGET_SERVER_URL
    from src.core.models import TargetServerConfig, CommandOutputPayload, DispatchReceipt
    from src.vault import db
except (ImportError, ModuleNotFoundError):
    from .config import DEFAULT_TARGET_SERVER_URL
    from .models import TargetServerConfig, CommandOutputPayload, DispatchReceipt
    from vault import db  # type: ignore

logger = logging.getLogger("dronzer_forwarder")


class HttpForwarderService:
    """Manages high-performance HTTP request dispatching with connection pooling and retries."""

    def __init__(
        self,
        initial_target_url: Optional[str] = None,
        config: Optional[TargetServerConfig] = None,
        client: Optional[httpx.AsyncClient] = None,
    ):
        if config is not None:
            self.config = config
        else:
            self.config = TargetServerConfig(target_url=initial_target_url or DEFAULT_TARGET_SERVER_URL)
        self.client = client
        self._internal_client: Optional[httpx.AsyncClient] = None
        self.history: List[DispatchReceipt] = []

    async def _get_client(self) -> httpx.AsyncClient:
        """Returns persistent connection-pooled HTTP client."""
        if self.client and not self.client.is_closed:
            return self.client
        if self._internal_client is None or self._internal_client.is_closed:
            limits = httpx.Limits(max_keepalive_connections=50, max_connections=200)
            self._internal_client = httpx.AsyncClient(
                timeout=self.config.timeout_seconds,
                limits=limits,
                follow_redirects=True,
            )
        return self._internal_client

    async def close(self):
        """Closes internal pooled HTTP client."""
        if self._internal_client and not self._internal_client.is_closed:
            await self._internal_client.aclose()
            self._internal_client = None

    def update_config(self, new_config: TargetServerConfig):
        self.config = new_config
        logger.info(f"Target destination updated to: {self.config.target_url}")

    async def send_output_to_server(
        self, payload: CommandOutputPayload, custom_url: Optional[str] = None
    ) -> DispatchReceipt:
        raw_url = (custom_url if custom_url is not None else self.config.target_url).strip()
        if not raw_url:
            return DispatchReceipt(
                dispatch_id=payload.dispatch_id,
                command=payload.command,
                target_url="local-vault-only",
                http_status=200,
                success=True,
                elapsed_ms=0.0,
                response_body="Stored locally (no external TARGET_SERVER_URL configured)",
            )
        url = raw_url.replace("{device_id}", payload.device_id).replace("{deviceid}", payload.device_id)
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "DRONZER-FastAPI-Bridge/2.1",
            "X-Dronzer-Device": payload.device_id,
            "X-Dronzer-Command": payload.command,
            "X-Dronzer-Dispatch-Id": payload.dispatch_id,
            **self.config.custom_headers,
        }
        if self.config.auth_header:
            headers["Authorization"] = self.config.auth_header

        start_time = time.perf_counter()
        json_body = payload.model_dump()
        receipt = DispatchReceipt(
            dispatch_id=payload.dispatch_id,
            command=payload.command,
            target_url=url,
            http_status=0,
            success=False,
            elapsed_ms=0.0,
        )

        client = await self._get_client()

        for attempt in range(self.config.max_retries + 1):
            try:
                response = await client.post(
                    url, json=json_body, headers=headers, timeout=self.config.timeout_seconds
                )

                elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
                receipt.http_status = response.status_code
                receipt.elapsed_ms = elapsed_ms
                receipt.response_body = response.text[:400]
                receipt.success = 200 <= response.status_code < 300

                if receipt.success:
                    logger.info(f"<-- !{payload.command:<10} │ {response.status_code} │ {elapsed_ms:6.1f}ms │ -> {url}")
                    break
                else:
                    receipt.error = f"HTTP Error Status {response.status_code}"
                    logger.warning(f"Attempt {attempt+1}: HTTP {response.status_code} from {url}")

            except Exception as e:
                elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
                receipt.elapsed_ms = elapsed_ms
                receipt.error = str(e)
                logger.warning(f"Attempt {attempt+1} failed connecting to {url}: {e}")

        # Store in-memory and in SQLite DB
        self.history.insert(0, receipt)
        if len(self.history) > 500:
            self.history.pop()

        try:
            db.record_http_receipt(receipt.model_dump())
        except Exception as e:
            logger.error(f"Failed to record HTTP receipt in DB: {e}")

        return receipt


# Global forwarder instance
http_forwarder = HttpForwarderService()

