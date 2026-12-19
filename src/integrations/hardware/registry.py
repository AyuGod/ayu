"""
Persistent JSON registry for physical hardware devices, keyed by stable ID
(MAC address -> USB serial number -> UF2 board ID -> VID:PID:port).
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from integrations.hardware.models import DeviceMetadata

logger = logging.getLogger("AYU.Hardware.Registry")

_WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_REGISTRY_PATH = _WORKSPACE_ROOT / ".config" / "config" / "hardware" / "devices.json"


class HardwareRegistry:
    """Thread-safe persistent device registry."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else DEFAULT_REGISTRY_PATH
        self._lock = threading.RLock()
        self._devices: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.path.is_file():
                self._devices = {}
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._devices = raw.get("devices", raw) if "devices" in raw and isinstance(raw["devices"], dict) else raw
                else:
                    self._devices = {}
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning("Failed reading hardware registry %s: %s", self.path, exc)
                self._devices = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "devices": self._devices,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def upsert(self, meta: DeviceMetadata) -> DeviceMetadata:
        """Insert or update a device while preserving user labels/roles/last_firmware."""
        key = meta.stable_key()
        with self._lock:
            existing = self._devices.get(key)
            if existing:
                meta.friendly_name = meta.friendly_name or existing.get("friendly_name")
                meta.role = meta.role or existing.get("role")
                meta.last_firmware = meta.last_firmware or existing.get("last_firmware")
                meta.mac_address = meta.mac_address or existing.get("mac_address")
                meta.chip_model = meta.chip_model or existing.get("chip_model")
                meta.flash_size = meta.flash_size or existing.get("flash_size")
                meta.psram_size = meta.psram_size or existing.get("psram_size")
                meta.fqbn_hint = meta.fqbn_hint or existing.get("fqbn_hint")
            meta.last_seen = datetime.now(timezone.utc).isoformat()
            self._devices[key] = meta.to_dict()
            self._save()
            return meta

    def set_label(
        self,
        key_or_port: str,
        *,
        friendly_name: str | None = None,
        role: str | None = None,
        last_firmware: str | None = None,
    ) -> dict[str, Any] | None:
        """Update friendly name, role, or last flashed firmware for a registered device."""
        target_key = self._resolve_key(key_or_port)
        if not target_key:
            return None
        with self._lock:
            rec = self._devices[target_key]
            if friendly_name is not None:
                rec["friendly_name"] = friendly_name.strip()
            if role is not None:
                rec["role"] = role.strip()
            if last_firmware is not None:
                rec["last_firmware"] = last_firmware.strip()
            rec["last_seen"] = datetime.now(timezone.utc).isoformat()
            self._save()
            return dict(rec)

    def _resolve_key(self, key_or_port: str) -> str | None:
        needle = (key_or_port or "").strip().lower()
        if not needle:
            return None
        with self._lock:
            for key, rec in self._devices.items():
                if key.lower() == needle:
                    return key
                if str(rec.get("port") or "").lower() == needle:
                    return key
                if str(rec.get("mac_address") or "").lower() == needle:
                    return key
                if str(rec.get("serial_number") or "").lower() == needle:
                    return key
                if str(rec.get("friendly_name") or "").lower() == needle:
                    return key
        return None

    def get(self, key_or_port: str) -> dict[str, Any] | None:
        k = self._resolve_key(key_or_port)
        if not k:
            return None
        with self._lock:
            return dict(self._devices[k])

    def list_all(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._devices.values()]

