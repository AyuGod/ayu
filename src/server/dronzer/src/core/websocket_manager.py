"""
WebSocket Connection Manager for DRONZER Devices and Operator Dashboards.
Handles real-time bidirectional communication, device telemetry updates,
active heartbeat monitoring for connection drops, and command execution futures.
"""

import json
import asyncio
import logging
from datetime import datetime, timezone
from typing import Dict, Set, Optional, Any
from fastapi import WebSocket

try:
    from src.vault import db
except (ImportError, ModuleNotFoundError):
    from vault import db  # type: ignore

logger = logging.getLogger("dronzer_ws")


class WebSocketConnectionManager:
    """Manages active WebSocket connections for Android devices and operators."""

    def __init__(self):
        self.device_connections: Dict[str, WebSocket] = {}
        self.device_metadata: Dict[str, Dict[str, Any]] = {}
        self.operator_connections: Set[WebSocket] = set()
        self.pending_futures: Dict[str, asyncio.Future] = {}
        self._heartbeat_task: Optional[asyncio.Task] = None

    async def connect_device(
        self,
        device_id: str,
        websocket: WebSocket,
        metadata: Optional[Dict[str, Any]] = None,
        ip_address: Optional[str] = None,
    ):
        """Registers a connected device, cleans up any previous stale socket, and persists telemetry."""
        await websocket.accept()

        # Clean up any stale existing socket for the same device ID
        old_ws = self.device_connections.get(device_id)
        if old_ws and old_ws != websocket:
            try:
                await old_ws.close()
            except Exception:
                pass

        self.device_connections[device_id] = websocket

        meta = metadata or {
            "device_id": device_id,
            "connected_at": datetime.now(timezone.utc).isoformat(),
            "model": "Unknown Android",
            "status": "online",
        }
        meta["device_id"] = device_id
        meta["status"] = "online"
        self.device_metadata[device_id] = meta

        # Persist device status to database
        db.upsert_device(meta, ip_address=ip_address)

        logger.info(f"Connected    │ {device_id:<20} │ IP: {ip_address}")
        await self.broadcast_to_operators({
            "event": "device_connected",
            "device_id": device_id,
            "metadata": meta,
        })

    def get_online_devices(self) -> list:
        """Returns a list of currently connected online devices with their metadata."""
        devices = []
        for dev_id, ws in list(self.device_connections.items()):
            meta = self.device_metadata.get(dev_id, {})
            devices.append({
                "device_id": dev_id,
                "model": meta.get("model", "Android Device"),
                "brand": meta.get("brand", "Unknown"),
                "status": "online",
                "last_seen": meta.get("last_seen", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),
                "android_version": meta.get("android_version", "Unknown"),
            })
        return devices

    def disconnect_device(self, device_id: str, websocket: Optional[WebSocket] = None):
        """Cleans up disconnected device, cancels pending futures, and updates DB status to offline."""
        if websocket is not None:
            active_ws = self.device_connections.get(device_id)
            if active_ws and active_ws != websocket:
                # A newer WebSocket connection has already replaced this socket. Ignore stale disconnect.
                logger.debug(f"Ignoring stale disconnect for {device_id}")
                return

        if device_id in self.device_connections:
            del self.device_connections[device_id]

        if device_id in self.device_metadata:
            self.device_metadata.pop(device_id)

        # Cancel any pending futures for this device
        prefix = f"{device_id}:"
        for k in list(self.pending_futures.keys()):
            if k.startswith(prefix):
                fut = self.pending_futures.pop(k, None)
                if fut and not fut.done():
                    fut.cancel()

        # Mark offline in DB
        db.set_device_status(device_id, "offline")

        logger.info(f"Disconnected │ {device_id:<20}")
        asyncio.create_task(self.broadcast_to_operators({
            "event": "device_disconnected",
            "device_id": device_id,
        }))

    async def connect_operator(self, websocket: WebSocket):
        """Accepts and registers an operator/dashboard connection."""
        await websocket.accept()
        self.operator_connections.add(websocket)
        logger.info(f"Operator IN  │ Active operators: {len(self.operator_connections)}")

    def disconnect_operator(self, websocket: WebSocket):
        """Unregisters an operator WebSocket."""
        self.operator_connections.discard(websocket)
        logger.info(f"Operator OUT │ Remaining operators: {len(self.operator_connections)}")

    async def broadcast_to_operators(self, message: Dict[str, Any]):
        """Dispatches real-time events to all active dashboard operator sessions concurrently."""
        if not self.operator_connections:
            return

        async def _safe_send_op(op: WebSocket):
            try:
                await asyncio.wait_for(op.send_json(message), timeout=2.0)
                return None
            except Exception:
                return op

        dead_ops = await asyncio.gather(*[_safe_send_op(op) for op in list(self.operator_connections)], return_exceptions=True)
        for dead in dead_ops:
            if isinstance(dead, WebSocket):
                self.operator_connections.discard(dead)

    async def relay_message(
        self,
        from_device: str,
        target_device: str,
        payload: Any,
        message_type: str = "peer_message",
    ) -> Dict[str, Any]:
        """
        Relays a direct message or command from one client device to another target device
        through the server WebSocket bridge without needing any external infrastructure.
        """
        target_ws = self.device_connections.get(target_device)
        now_iso = datetime.now(timezone.utc).isoformat()

        if not target_ws:
            return {
                "status": "undelivered",
                "error": f"Target device '{target_device}' is offline or not connected.",
                "from_device": from_device,
                "target_device": target_device,
                "timestamp": now_iso,
            }

        relay_envelope = {
            "type": message_type,
            "from_device": from_device,
            "target_device": target_device,
            "payload": payload,
            "timestamp": now_iso,
        }

        try:
            await asyncio.wait_for(target_ws.send_text(json.dumps(relay_envelope)), timeout=3.0)
            logger.info(f"Relayed peer message: '{from_device}' -> '{target_device}'")
            return {
                "status": "delivered",
                "from_device": from_device,
                "target_device": target_device,
                "timestamp": now_iso,
            }
        except Exception as e:
            logger.error(f"Failed to relay message from '{from_device}' to '{target_device}': {e}")
            self.disconnect_device(target_device, websocket=target_ws)
            return {
                "status": "failed",
                "error": f"Connection to target device '{target_device}' dropped: {e}",
                "from_device": from_device,
                "target_device": target_device,
                "timestamp": now_iso,
            }

    async def send_command_to_device(
        self, device_id: str, command_str: str, dispatch_id: Optional[str] = None
    ) -> bool:
        """Sends command instruction string down to specific device WebSocket."""
        ws = self.device_connections.get(device_id)
        if not ws:
            return False
        try:
            payload = {"type": "command", "command": command_str}
            if dispatch_id:
                payload["dispatch_id"] = dispatch_id
            await ws.send_text(json.dumps(payload))
            return True
        except Exception as e:
            logger.error(f"Failed to send command to device {device_id} (connection dropped): {e}")
            self.disconnect_device(device_id, websocket=ws)
            return False

    async def execute_and_await_output(
        self,
        device_id: str,
        command_str: str,
        timeout: float = 12.0,
        dispatch_id: Optional[str] = None,
    ) -> Optional[Any]:
        """Sends command to device and awaits response with timeout."""
        cmd_name = command_str.split()[0].lower().removeprefix("!")
        cmd_key = f"{device_id}:{dispatch_id}" if dispatch_id else f"{device_id}:{cmd_name}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self.pending_futures[cmd_key] = future

        # Also store secondary key by cmd_name for fallback matching
        if dispatch_id:
            self.pending_futures[f"{device_id}:{cmd_name}"] = future

        sent = await self.send_command_to_device(device_id, command_str, dispatch_id=dispatch_id)
        if not sent:
            self.pending_futures.pop(cmd_key, None)
            if dispatch_id:
                self.pending_futures.pop(f"{device_id}:{cmd_name}", None)
            return None

        try:
            result = await asyncio.wait_for(future, timeout=timeout)
            return result
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return None
        finally:
            self.pending_futures.pop(cmd_key, None)
            if dispatch_id:
                self.pending_futures.pop(f"{device_id}:{cmd_name}", None)

    def resolve_pending_command(
        self,
        device_id: str,
        cmd_name: str,
        output: Any,
        dispatch_id: Optional[str] = None,
    ) -> bool:
        """Resolves future when device returns output for a command. Returns True if a future was resolved."""
        # 1. Try resolving by dispatch_id first
        if dispatch_id:
            key_id = f"{device_id}:{dispatch_id}"
            fut = self.pending_futures.get(key_id)
            if fut and not fut.done():
                fut.set_result(output)
                return True

        # 2. Fallback to resolving by command name
        key_cmd = f"{device_id}:{cmd_name.lower().removeprefix('!')}"
        fut = self.pending_futures.get(key_cmd)
        if fut and not fut.done():
            fut.set_result(output)
            return True

        return False

    async def _ping_single_device(self, dev_id: str, ws: WebSocket, payload: str):
        """Pings a single device with a strict 2.5s send timeout to isolate slow sockets."""
        try:
            await asyncio.wait_for(ws.send_text(payload), timeout=2.5)
        except Exception as e:
            logger.warning(f"Connection drop detected for device '{dev_id}': {e}")
            self.disconnect_device(dev_id, websocket=ws)

    async def _ping_single_operator(self, op_ws: WebSocket, payload: Dict[str, Any]):
        """Pings an operator socket with timeout shield."""
        try:
            await asyncio.wait_for(op_ws.send_json(payload), timeout=2.0)
            return None
        except Exception:
            return op_ws

    async def start_heartbeat_loop(self, interval_seconds: float = 20.0):
        """
        Continuous background heartbeat loop optimized for 100+ concurrent clients.
        Sends keepalive pings across all devices in parallel rather than serially,
        preventing any slow or high-latency 4G edge socket from delaying the fleet.
        """
        logger.info(f"WebSocket parallel heartbeat monitor active (interval: {interval_seconds}s).")
        try:
            while True:
                await asyncio.sleep(interval_seconds)
                now_iso = datetime.now(timezone.utc).isoformat()

                # 1. Concurrent Heartbeat for all connected edge devices
                if self.device_connections:
                    ping_payload = json.dumps({"type": "ping", "timestamp": now_iso})
                    device_tasks = [
                        self._ping_single_device(dev_id, ws, ping_payload)
                        for dev_id, ws in list(self.device_connections.items())
                    ]
                    await asyncio.gather(*device_tasks, return_exceptions=True)

                # 2. Concurrent Heartbeat for operator dashboard sessions
                if self.operator_connections:
                    op_payload = {"event": "ping", "timestamp": now_iso}
                    op_tasks = [
                        self._ping_single_operator(op_ws, op_payload)
                        for op_ws in list(self.operator_connections)
                    ]
                    dead_operators = await asyncio.gather(*op_tasks, return_exceptions=True)
                    for dead_op in dead_operators:
                        if isinstance(dead_op, WebSocket):
                            self.disconnect_operator(dead_op)

        except asyncio.CancelledError:
            logger.info("WebSocket heartbeat monitor stopped.")
        except Exception as e:
            logger.error(f"WebSocket heartbeat monitor error: {e}")

    async def shutdown_all(self):
        """Cleanly closes all active device and operator WebSockets and cancels pending futures."""
        if self._heartbeat_task and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
            self._heartbeat_task = None

        logger.info(
            f"Closing active WebSockets ({len(self.device_connections)} devices, {len(self.operator_connections)} operators)..."
        )
        for dev_id, ws in list(self.device_connections.items()):
            try:
                await ws.close(code=1001, reason="Server shutting down")
            except Exception:
                pass
            db.set_device_status(dev_id, "offline")
        self.device_connections.clear()
        self.device_metadata.clear()

        for op_ws in list(self.operator_connections):
            try:
                await op_ws.close(code=1001, reason="Server shutting down")
            except Exception:
                pass
        self.operator_connections.clear()

        for fut in list(self.pending_futures.values()):
            if not fut.done():
                fut.cancel()
        self.pending_futures.clear()


# Global WebSocket connection manager instance
ws_manager = WebSocketConnectionManager()
