"""
Danger-Restricted Universal Hardware & Firmware Tool (`hardware_device`).
═════════════════════════════════════════════════════════════════════════
Follows A.Y.U.'s exact dispatcher contract (`handler(args, context)`),
reuses `tools.registry.task_progress.emit_task_event` directly (no duplicate
proactive speaker/queue logic), and enforces the 3-tier safety pattern from
`phone_adb`:
  - Tier 1 (Read-Only / Dry-Run, runs immediately):
      list_devices, probe_device, list_tools, inspect_firmware,
      compile_firmware, read_serial_snapshot, get_registry
  - Tier 2 (Mutating — Requires `confirmed=true` after user approval):
      flash_firmware, copy_to_device, label_device, reset_device
  - Tier 3 (Hard-Blocked):
      efuse/bootloader tampering, raw `erase_flash`, arbitrary shell commands.
"""

from __future__ import annotations

import logging
import re
import shutil
import time
from pathlib import Path
from typing import Any

from integrations.hardware import (
    DeviceMetadata,
    DeviceWatcher,
    HardwareRegistry,
    compile_firmware,
    deep_probe_device,
    detect_firmware_project,
    flash_firmware,
    format_device_announcement,
    list_available_toolchains,
    probe_all_devices,
    read_serial_snapshot,
)
from tools.registry import registry
from tools.registry.task_progress import emit_task_event

logger = logging.getLogger("AYU.Tools.Hardware")

_TIER1_ACTIONS: frozenset[str] = frozenset({
    "list_devices",
    "probe_device",
    "list_tools",
    "inspect_firmware",
    "compile_firmware",
    "read_serial_snapshot",
    "get_registry",
})

_TIER2_ACTIONS: frozenset[str] = frozenset({
    "flash_firmware",
    "copy_to_device",
    "label_device",
    "reset_device",
})

_BLOCKED_PATTERNS: re.Pattern[str] = re.compile(
    r"\b(erase_flash|espefuse|write_efuse|burn_efuse|chip_erase|mass_erase|rm\s+-rf|format\s+[a-z]:)\b",
    re.IGNORECASE,
)

_registry_singleton: HardwareRegistry | None = None
_watcher_singleton: DeviceWatcher | None = None


def _get_registry() -> HardwareRegistry:
    global _registry_singleton
    if _registry_singleton is None:
        _registry_singleton = HardwareRegistry()
    return _registry_singleton


def start_hardware_watcher(
    context: dict[str, Any] | None = None,
    *,
    poll_interval_s: float = 1.5,
    auto_deep_probe_idle: bool = False,
) -> DeviceWatcher:
    """Start (or update) the background DeviceWatcher using A.Y.U.'s shared context dict."""
    global _watcher_singleton
    if _watcher_singleton is None:
        _watcher_singleton = DeviceWatcher(
            registry=_get_registry(),
            context=context,
            poll_interval_s=poll_interval_s,
            auto_deep_probe_idle=auto_deep_probe_idle,
        )
    elif context is not None:
        _watcher_singleton.context = context
    _watcher_singleton.start()
    return _watcher_singleton


def stop_hardware_watcher(timeout: float = 3.0) -> None:
    """Stop the background DeviceWatcher if it is running."""
    global _watcher_singleton
    if _watcher_singleton is not None:
        _watcher_singleton.stop(timeout=timeout)


def _find_connected_device(target: str | None) -> DeviceMetadata | None:
    devices = probe_all_devices(deep=False, include_pnp=True)
    if not devices:
        return None
    if not target:
        return devices[0] if len(devices) == 1 else None
    needle = target.strip().lower()
    for dev in devices:
        if (dev.port or "").lower() == needle:
            return dev
        if (dev.drive_path or "").lower() == needle:
            return dev
        if (dev.mac_address or "").lower() == needle:
            return dev
        if (dev.serial_number or "").lower() == needle:
            return dev
        if dev.stable_key().lower() == needle:
            return dev
        if (dev.friendly_name or "").lower() == needle:
            return dev
    return None


def _is_blocked_input(*values: str | None) -> str | None:
    for val in values:
        if not val:
            continue
        m = _BLOCKED_PATTERNS.search(val)
        if m:
            return f"Blocked destructive/fuse operation keyword '{m.group(1)}'."
    return None


def _pulse_dtr_reset(port: str) -> tuple[bool, str]:
    """Perform a simple DTR/RTS hardware reset pulse on a serial port."""
    try:
        import serial

        with serial.Serial(port=port, baudrate=115200, timeout=0.1) as ser:
            ser.dtr = False
            ser.rts = True
            time.sleep(0.1)
            ser.rts = False
        return True, f"Sent hardware reset pulse to {port}."
    except Exception as exc:
        return False, f"Reset failed on {port}: {exc}"


async def execute_hardware_device(
    args: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a 3-tier gated hardware discovery or firmware operation."""
    ctx = context if isinstance(context, dict) else {}
    act = str(args.get("action") or "").strip().lower()
    target = args.get("target")
    firmware_path = args.get("firmware_path")
    fqbn = args.get("fqbn")
    env = args.get("env")
    flash_offset = str(args.get("flash_offset") or "0x10000")
    label = args.get("label")
    role = args.get("role")
    baudrate = int(args.get("baudrate") or 115200)
    duration_s = float(args.get("duration_s") or 2.0)
    confirmed = bool(args.get("confirmed", False))
    capture_boot_log = bool(args.get("capture_boot_log", False))

    def _emit_ok(stage: str, msg: str) -> None:
        emit_task_event(ctx, phase="completed", task_name=f"hardware_{stage}", message=msg, speak=True)

    def _emit_err(stage: str, msg: str, hint: str | None = None) -> None:
        full = f"{msg} Hint: {hint}" if hint else msg
        emit_task_event(
            ctx,
            phase="failed",
            task_name=f"hardware_{stage}",
            message=full,
            speak=True,
            priority="high",
        )

    blocked_reason = _is_blocked_input(act, target, firmware_path, fqbn, env, label, role)
    if blocked_reason:
        _emit_err(act or "blocked", blocked_reason)
        return {"success": False, "tier": 3, "error": blocked_reason}

    if act not in _TIER1_ACTIONS and act not in _TIER2_ACTIONS:
        return {
            "success": False,
            "error": f"Unknown hardware_device action '{act}'.",
            "allowed_actions": sorted(_TIER1_ACTIONS | _TIER2_ACTIONS),
        }

    # ---------------- Tier 1: Read-Only / Dry-Run ----------------
    if act == "list_devices":
        devices = probe_all_devices(deep=False, include_pnp=True)
        hw_reg = _get_registry()
        enriched = [hw_reg.upsert(d).to_dict() for d in devices]
        return {"success": True, "count": len(enriched), "devices": enriched}

    if act == "get_registry":
        hw_reg = _get_registry()
        records = hw_reg.list_all()
        return {"success": True, "count": len(records), "path": str(hw_reg.path), "devices": records}

    if act == "list_tools":
        tools = list_available_toolchains()
        installed = [k for k, v in tools.items() if v["installed"]]
        return {"success": True, "installed_count": len(installed), "tools": tools}

    if act == "probe_device":
        dev = _find_connected_device(target)
        if dev is None:
            err = "No matching connected device found. Call list_devices or specify target port/drive."
            _emit_err("probe", err)
            return {"success": False, "error": err}
        probed = deep_probe_device(dev)
        saved = _get_registry().upsert(probed)
        _emit_ok("detect", format_device_announcement(saved, event="connected", detailed=True))
        return {"success": True, "device": saved.to_dict()}

    if act == "inspect_firmware":
        if not firmware_path:
            return {"success": False, "error": "firmware_path is required for inspect_firmware."}
        proj = detect_firmware_project(firmware_path)
        if proj is None:
            err = f"No recognized firmware project found at '{firmware_path}'."
            _emit_err("inspect", err)
            return {"success": False, "error": err}
        _emit_ok("inspect", f"[{Path(proj.entry_file).name}] Detected {proj.project_type} firmware (tool: {proj.required_tool}).")
        return {"success": True, "project": proj.to_dict()}

    if act == "compile_firmware":
        if not firmware_path:
            return {"success": False, "error": "firmware_path is required for compile_firmware."}
        res = compile_firmware(firmware_path, fqbn=fqbn, env=env)
        name = Path(firmware_path).name
        if res.success:
            _emit_ok("compile", f"[{name}] Compiled successfully with {res.tool}.")
        else:
            err_msg = res.errors[0] if res.errors else f"Compile exited with code {res.returncode}."
            _emit_err("compile", f"[{name}] {err_msg}", hint=res.install_hint)
        return res.to_dict()

    if act == "read_serial_snapshot":
        port = target
        if not port:
            dev = _find_connected_device(None)
            port = dev.port if dev else None
        if not port:
            return {"success": False, "error": "Specify target COM/serial port for read_serial_snapshot."}
        text = read_serial_snapshot(port, baudrate=baudrate, duration_s=duration_s)
        return {"success": True, "port": port, "output": text}

    # ---------------- Tier 2: Mutating (Confirmation Gate) ----------------
    if not confirmed:
        dev_preview = _find_connected_device(target) if target else None
        return {
            "success": False,
            "requires_confirmation": True,
            "tier": 2,
            "action": act,
            "target": target,
            "device": dev_preview.to_dict() if dev_preview else None,
            "firmware_path": firmware_path,
            "fqbn": fqbn,
            "warning": (
                f"Action '{act}' modifies hardware state or device metadata. "
                "Ask the user for explicit confirmation, then retry with confirmed=true."
            ),
        }

    if act == "label_device":
        if not target:
            return {"success": False, "error": "target (port, MAC, serial, or stable key) is required."}
        updated = _get_registry().set_label(target, friendly_name=label, role=role)
        if updated is None:
            return {"success": False, "error": f"Device '{target}' not found in registry."}
        return {"success": True, "device": updated}

    if act == "reset_device":
        dev = _find_connected_device(target)
        port = dev.port if dev else target
        if not port:
            return {"success": False, "error": "target COM/serial port is required for reset_device."}
        ok, msg = _pulse_dtr_reset(port)
        if ok:
            _emit_ok("reset", f"[{port}] {msg}")
        else:
            _emit_err("reset", f"[{port}] {msg}")
        return {"success": ok, "port": port, "output": msg}

    if act == "copy_to_device":
        if not firmware_path or not target:
            return {"success": False, "error": "firmware_path and target drive path are required."}
        src = Path(firmware_path).expanduser().resolve()
        dst_dir = Path(target).expanduser().resolve()
        if not src.is_file():
            err = f"Source file not found: '{src}'."
            _emit_err("copy", f"[{dst_dir}] {err}")
            return {"success": False, "error": err}
        if not dst_dir.is_dir():
            err = f"Target drive/directory not found: '{dst_dir}'."
            _emit_err("copy", f"[{dst_dir}] {err}")
            return {"success": False, "error": err}
        dst = dst_dir / src.name
        try:
            shutil.copy2(src, dst)
            msg = f"Copied {src.name} to {dst_dir}."
            _emit_ok("copy", f"[{dst_dir}] {msg}")
            return {"success": True, "target": str(dst), "output": msg}
        except OSError as exc:
            _emit_err("copy", f"[{dst_dir}] {exc}")
            return {"success": False, "error": str(exc)}

    if act == "flash_firmware":
        if not firmware_path:
            return {"success": False, "error": "firmware_path is required for flash_firmware."}
        dev = _find_connected_device(target)
        if dev is None:
            err = "No matching connected device found. Call list_devices or pass target port/drive."
            _emit_err("flash", err)
            return {"success": False, "error": err}
        res = flash_firmware(
            firmware_path,
            dev,
            confirmed=True,
            fqbn=fqbn,
            env=env,
            flash_offset=flash_offset,
            capture_boot_log=capture_boot_log,
        )
        if res.success:
            _get_registry().set_label(dev.stable_key(), last_firmware=str(Path(firmware_path).expanduser().resolve()))
            _emit_ok("flash", f"[{res.target}] Flashed {Path(firmware_path).name} successfully using {res.tool}.")
        else:
            _emit_err(
                "flash",
                f"[{res.target}] {res.error or f'Flash exited with code {res.returncode}.'}",
                hint=res.install_hint,
            )
        return res.to_dict()

    return {"success": False, "error": f"Unhandled action '{act}'."}


_HARDWARE_DEVICE_SCHEMA: dict[str, Any] = {
    "name": "hardware_device",
    "description": (
        "Discover connected microcontrollers, flight controllers & USB devices (ESP32/ESP8266, "
        "ArduPilot/Pixhawk/CubePilot/Holybro MAVLink, Arduino, RP2040/RP2350, STM32, Teensy, "
        "Nordic nRF, MicroPython, CircuitPython, debug probes), inspect chip/protocol metadata "
        "using a multi-prober fallback chain (arduino-cli, passive MAVLink/serial banner, esptool, "
        "st-info, dfu-util, mpremote), and safely detect/compile/flash firmware (.ino, platformio.ini, "
        "ESP-IDF, Rust, .py, .bin, .hex, .uf2). "
        "Tier-1 read-only/dry-run actions ('list_devices', 'probe_device', 'list_tools', 'inspect_firmware', "
        "'compile_firmware', 'read_serial_snapshot', 'get_registry') run immediately. "
        "Tier-2 mutating actions ('flash_firmware', 'copy_to_device', 'label_device', 'reset_device') "
        "REQUIRE confirmed=true after showing the target port, chip model, UID/MAC, firmware path, "
        "and overwrite warning to the user. Destructive erase/efuse commands are hard-blocked."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": sorted(_TIER1_ACTIONS | _TIER2_ACTIONS),
                "description": "Hardware or firmware action to perform.",
            },
            "target": {
                "type": "string",
                "description": "Device port (e.g. COM5), UF2 drive path, MAC address, serial number, or friendly name.",
            },
            "firmware_path": {
                "type": "string",
                "description": "Path to firmware directory or file (.ino, platformio.ini, code.py, main.py, .bin, .hex, .uf2).",
            },
            "fqbn": {
                "type": "string",
                "description": "Optional Arduino FQBN override (e.g. esp32:esp32:esp32, esp32:esp32:esp32s3, arduino:avr:uno).",
            },
            "env": {
                "type": "string",
                "description": "Optional PlatformIO environment name.",
            },
            "flash_offset": {
                "type": "string",
                "description": "Hex offset for raw .bin flashing via esptool (default 0x10000).",
            },
            "label": {
                "type": "string",
                "description": "Friendly name when calling label_device.",
            },
            "role": {
                "type": "string",
                "description": "Optional board role description when calling label_device.",
            },
            "baudrate": {
                "type": "integer",
                "description": "Baud rate for read_serial_snapshot (default 115200).",
            },
            "duration_s": {
                "type": "number",
                "description": "Capture duration in seconds for read_serial_snapshot (default 2.0).",
            },
            "confirmed": {
                "type": "boolean",
                "description": "Must be true for Tier-2 mutating actions after explicit user confirmation.",
            },
            "capture_boot_log": {
                "type": "boolean",
                "description": "If true, captures ~2s of serial boot output after flashing.",
            },
        },
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "scope": "all",
    "tier": "primary_native",
    "mcp_mirror": None,
}

registry.register(
    "hardware_device",
    schema=_HARDWARE_DEVICE_SCHEMA,
    handler=execute_hardware_device,
    scope="all",
    toolset="hardware",
    source="native",
)

__all__ = [
    "execute_hardware_device",
    "start_hardware_watcher",
    "stop_hardware_watcher",
]
