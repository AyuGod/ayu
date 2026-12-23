"""
Data models for universal microcontroller & USB device discovery,
metadata probing, firmware project detection, and compile/flash results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class DeviceFamily(str, Enum):
    """Normalized microcontroller / USB device family classifications."""

    ESPRESSIF = "espressif"
    ARDUINO = "arduino"
    RP2 = "rp2"
    STM32 = "stm32"
    TEENSY = "teensy"
    NORDIC = "nordic"
    MICROPYTHON = "micropython"
    CIRCUITPYTHON = "circuitpython"
    DEBUG_PROBE = "debug_probe"
    FLIGHT_CONTROLLER = "flight_controller"
    ANDROID = "android"
    GENERIC_USB = "generic_usb"


@dataclass
class DeviceMetadata:
    """Unified metadata record for any serial, UF2, DFU, or PnP device."""

    device_id: str
    family: DeviceFamily = DeviceFamily.GENERIC_USB
    port: str | None = None
    drive_path: str | None = None
    vid: int | None = None
    pid: int | None = None
    serial_number: str | None = None
    manufacturer: str | None = None
    description: str | None = None
    hwid: str | None = None
    chip_model: str | None = None
    chip_revision: str | None = None
    cpu_features: str | None = None
    crystal_mhz: str | None = None
    mac_address: str | None = None
    flash_size: str | None = None
    psram_size: str | None = None
    fqbn_hint: str | None = None
    bootloader_info: str | None = None
    board_id: str | None = None
    friendly_name: str | None = None
    role: str | None = None
    last_firmware: str | None = None
    probe_source: str = "passive"
    is_bridge: bool = False
    busy: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    last_seen: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def vid_pid(self) -> str | None:
        if self.vid is None or self.pid is None:
            return None
        return f"{self.vid:04X}:{self.pid:04X}"

    def stable_key(self) -> str:
        """Best persistent identifier across COM port renumbering."""
        if self.mac_address:
            return f"mac:{self.mac_address.lower()}"
        if self.serial_number:
            return f"sn:{self.serial_number.strip()}"
        if self.board_id and self.drive_path:
            return f"uf2:{self.board_id}:{self.drive_path}"
        if self.vid_pid and self.port:
            return f"usb:{self.vid_pid}:{self.port}"
        if self.port:
            return f"port:{self.port}"
        if self.drive_path:
            return f"drive:{self.drive_path}"
        return self.device_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "stable_key": self.stable_key(),
            "family": self.family.value,
            "port": self.port,
            "drive_path": self.drive_path,
            "vid_pid": self.vid_pid,
            "vid": self.vid,
            "pid": self.pid,
            "serial_number": self.serial_number,
            "manufacturer": self.manufacturer,
            "description": self.description,
            "hwid": self.hwid,
            "chip_model": self.chip_model,
            "chip_revision": self.chip_revision,
            "cpu_features": self.cpu_features,
            "crystal_mhz": self.crystal_mhz,
            "mac_address": self.mac_address,
            "flash_size": self.flash_size,
            "psram_size": self.psram_size,
            "fqbn_hint": self.fqbn_hint,
            "bootloader_info": self.bootloader_info,
            "board_id": self.board_id,
            "friendly_name": self.friendly_name,
            "role": self.role,
            "last_firmware": self.last_firmware,
            "probe_source": self.probe_source,
            "is_bridge": self.is_bridge,
            "busy": self.busy,
            "extra": dict(self.extra),
            "last_seen": self.last_seen,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeviceMetadata:
        raw_family = str(data.get("family") or DeviceFamily.GENERIC_USB.value)
        try:
            family = DeviceFamily(raw_family)
        except ValueError:
            family = DeviceFamily.GENERIC_USB
        return cls(
            device_id=str(data.get("device_id") or data.get("stable_key") or "unknown"),
            family=family,
            port=data.get("port"),
            drive_path=data.get("drive_path"),
            vid=data.get("vid"),
            pid=data.get("pid"),
            serial_number=data.get("serial_number"),
            manufacturer=data.get("manufacturer"),
            description=data.get("description"),
            hwid=data.get("hwid"),
            chip_model=data.get("chip_model"),
            chip_revision=data.get("chip_revision"),
            cpu_features=data.get("cpu_features"),
            crystal_mhz=data.get("crystal_mhz"),
            mac_address=data.get("mac_address"),
            flash_size=data.get("flash_size"),
            psram_size=data.get("psram_size"),
            fqbn_hint=data.get("fqbn_hint"),
            bootloader_info=data.get("bootloader_info"),
            board_id=data.get("board_id"),
            friendly_name=data.get("friendly_name"),
            role=data.get("role"),
            last_firmware=data.get("last_firmware"),
            probe_source=str(data.get("probe_source") or "registry"),
            is_bridge=bool(data.get("is_bridge", False)),
            busy=bool(data.get("busy", False)),
            extra=dict(data.get("extra") or {}),
            last_seen=str(data.get("last_seen") or datetime.now(timezone.utc).isoformat()),
        )


@dataclass
class FirmwareProject:
    """Detected firmware project or prebuilt binary artifact."""

    root: str
    entry_file: str
    project_type: str
    required_tool: str
    compatible_families: list[str] = field(default_factory=list)
    detected_targets: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "entry_file": self.entry_file,
            "project_type": self.project_type,
            "required_tool": self.required_tool,
            "compatible_families": list(self.compatible_families),
            "detected_targets": list(self.detected_targets),
            "extra": dict(self.extra),
        }


@dataclass
class BuildResult:
    """Outcome of a dry-run firmware compilation."""

    success: bool
    tool: str
    command: list[str] = field(default_factory=list)
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    errors: list[str] = field(default_factory=list)
    artifact_path: str | None = None
    install_hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "tool": self.tool,
            "command": list(self.command),
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "errors": list(self.errors),
            "artifact_path": self.artifact_path,
            "install_hint": self.install_hint,
        }


@dataclass
class FlashResult:
    """Outcome of a confirmed firmware upload/copy."""

    success: bool
    tool: str
    target: str
    command: list[str] = field(default_factory=list)
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    boot_log: str = ""
    install_hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "tool": self.tool,
            "target": self.target,
            "command": list(self.command),
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "error": self.error,
            "boot_log": self.boot_log,
            "install_hint": self.install_hint,
        }

