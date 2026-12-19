"""
Unified firmware compile & flash backend layer.
All subprocess invocations use strict argv lists with `shell=False` and timeouts.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from integrations.hardware.firmware_detector import (
    detect_firmware_project,
    is_project_compatible_with_device,
)
from integrations.hardware.models import BuildResult, DeviceMetadata, FlashResult, FirmwareProject
from integrations.hardware.probers import find_cli

logger = logging.getLogger("AYU.Hardware.CompilerFlasher")

INSTALL_HINTS: dict[str, str] = {
    "arduino-cli": "winget install ArduinoSA.CLI  (then: arduino-cli core install esp32:esp32)",
    "pio": "pip install platformio",
    "esptool": "pip install esptool",
    "mpremote": "pip install mpremote",
    "idf.py": "Install ESP-IDF and run export.ps1",
    "cargo": "Install Rustup and embedded target toolchain",
    "avrdude": "Install avrdude (or via arduino-cli core install arduino:avr)",
    "dfu-util": "winget install dfu-util (or Zadig + dfu-util)",
    "picotool": "Install picotool from Raspberry Pi Pico SDK",
    "stm32flash": "Install stm32flash",
    "openocd": "Install OpenOCD / probe-rs",
    "st-info": "Install stlink tools",
}

_TOOL_EXECUTABLES: dict[str, tuple[str, ...]] = {
    "arduino-cli": ("arduino-cli",),
    "pio": ("pio", "platformio"),
    "esptool": ("esptool", "esptool.py"),
    "mpremote": ("mpremote",),
    "idf.py": ("idf.py",),
    "cargo": ("cargo",),
    "avrdude": ("avrdude",),
    "dfu-util": ("dfu-util",),
    "picotool": ("picotool",),
    "stm32flash": ("stm32flash",),
    "openocd": ("openocd",),
    "st-info": ("st-info",),
}

# Optional hooks for pausing/resuming active serial readers (e.g., CSI dashboard.py).
_PORT_RELEASE_HOOKS: dict[str, Callable[[str], None]] = {}


def register_port_release_hook(port: str, callback: Callable[[str], None]) -> None:
    _PORT_RELEASE_HOOKS[port.upper()] = callback


def unregister_port_release_hook(port: str) -> None:
    _PORT_RELEASE_HOOKS.pop(port.upper(), None)


def list_available_toolchains() -> dict[str, dict[str, Any]]:
    """Return installed status, path, and install hints for all supported CLI toolchains."""
    status: dict[str, dict[str, Any]] = {}
    for key, candidates in _TOOL_EXECUTABLES.items():
        exe = find_cli(*candidates)
        status[key] = {
            "installed": exe is not None,
            "path": exe,
            "install_hint": None if exe else INSTALL_HINTS.get(key),
        }
    return status


def _extract_compiler_errors(text: str, limit: int = 20) -> list[str]:
    errors: list[str] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if re.search(r"\b(error|fatal error|undefined reference|failed)\b", line, re.IGNORECASE):
            errors.append(line)
            if len(errors) >= limit:
                break
    return errors


def _run_cmd(args: list[str], *, cwd: str | None = None, timeout: float = 180.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        check=False,
    )


def build_compile_command(
    project: FirmwareProject,
    *,
    fqbn: str | None = None,
    env: str | None = None,
) -> tuple[str, list[str] | None, str | None]:
    """Construct `(tool_key, argv, error)` for compiling a firmware project."""
    ptype = project.project_type
    if ptype == "arduino_ino":
        exe = find_cli(*_TOOL_EXECUTABLES["arduino-cli"])
        if not exe:
            return "arduino-cli", None, "arduino-cli is not installed."
        target_fqbn = (fqbn or "").strip() or "esp32:esp32:esp32"
        return "arduino-cli", [exe, "compile", "--fqbn", target_fqbn, project.root], None

    if ptype == "platformio":
        exe = find_cli(*_TOOL_EXECUTABLES["pio"])
        if not exe:
            return "pio", None, "PlatformIO (pio) is not installed."
        cmd = [exe, "run", "-d", project.root]
        if env:
            cmd.extend(["-e", env.strip()])
        return "pio", cmd, None

    if ptype == "esp_idf":
        exe = find_cli(*_TOOL_EXECUTABLES["idf.py"])
        if not exe:
            return "idf.py", None, "ESP-IDF (idf.py) is not installed."
        return "idf.py", [exe, "-C", project.root, "build"], None

    if ptype == "rust_embedded":
        exe = find_cli(*_TOOL_EXECUTABLES["cargo"])
        if not exe:
            return "cargo", None, "Cargo (Rust) is not installed."
        return "cargo", [exe, "build", "--release"], None

    if ptype in ("uf2_binary", "raw_bin", "intel_hex", "elf_binary", "micropython", "circuitpython"):
        return project.required_tool, [], None

    return project.required_tool, None, f"Unsupported firmware project type: '{ptype}'."


def compile_firmware(
    path: str | Path,
    *,
    fqbn: str | None = None,
    env: str | None = None,
    timeout: float = 180.0,
) -> BuildResult:
    """Safely compile a firmware project without touching any hardware device."""
    project = detect_firmware_project(path)
    if project is None:
        return BuildResult(
            success=False,
            tool="unknown",
            errors=[f"No recognized firmware project found at '{path}'."],
        )

    tool_key, cmd, err = build_compile_command(project, fqbn=fqbn, env=env)
    if err or cmd is None:
        return BuildResult(
            success=False,
            tool=tool_key,
            errors=[err or "Unable to construct compile command."],
            install_hint=INSTALL_HINTS.get(tool_key),
        )

    if cmd == []:
        return BuildResult(
            success=True,
            tool=tool_key,
            artifact_path=project.entry_file,
            stdout=f"No compilation needed for '{project.project_type}' artifact.",
        )

    try:
        res = _run_cmd(cmd, cwd=project.root if project.project_type == "rust_embedded" else None, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return BuildResult(
            success=False,
            tool=tool_key,
            command=cmd,
            errors=[str(exc)],
        )

    combined = f"{res.stdout}\n{res.stderr}"
    ok = res.returncode == 0
    return BuildResult(
        success=ok,
        tool=tool_key,
        command=cmd,
        returncode=res.returncode,
        stdout=res.stdout[-4000:],
        stderr=res.stderr[-4000:],
        errors=[] if ok else _extract_compiler_errors(combined),
        artifact_path=project.entry_file if ok else None,
    )


def read_serial_snapshot(port: str, baudrate: int = 115200, duration_s: float = 2.0) -> str:
    """Read a brief non-destructive serial log snapshot."""
    try:
        import serial
    except ImportError:
        return ""
    chunks: list[str] = []
    deadline = time.monotonic() + max(0.3, min(duration_s, 10.0))
    try:
        with serial.Serial(port=port, baudrate=baudrate, timeout=0.2) as ser:
            while time.monotonic() < deadline:
                data = ser.read(1024)
                if data:
                    chunks.append(data.decode("utf-8", errors="replace"))
    except Exception as exc:
        logger.debug("Serial snapshot failed on %s: %s", port, exc)
    return "".join(chunks)[-2000:]


def build_flash_command(
    project: FirmwareProject,
    device: DeviceMetadata,
    *,
    fqbn: str | None = None,
    env: str | None = None,
    flash_offset: str = "0x10000",
) -> tuple[str, list[str] | None, str | None]:
    """Construct `(tool_key, argv, error)` for flashing a firmware project onto a device."""
    ptype = project.project_type
    port = device.port

    if ptype == "arduino_ino":
        if not port:
            return "arduino-cli", None, "Target device has no serial port."
        exe = find_cli(*_TOOL_EXECUTABLES["arduino-cli"])
        if not exe:
            return "arduino-cli", None, "arduino-cli is not installed."
        target_fqbn = (fqbn or device.fqbn_hint or "esp32:esp32:esp32").strip()
        return "arduino-cli", [exe, "upload", "-p", port, "--fqbn", target_fqbn, project.root], None

    if ptype == "platformio":
        exe = find_cli(*_TOOL_EXECUTABLES["pio"])
        if not exe:
            return "pio", None, "PlatformIO (pio) is not installed."
        cmd = [exe, "run", "-d", project.root, "-t", "upload"]
        if env:
            cmd.extend(["-e", env.strip()])
        if port:
            cmd.extend(["--upload-port", port])
        return "pio", cmd, None

    if ptype == "esp_idf":
        if not port:
            return "idf.py", None, "Target device has no serial port."
        exe = find_cli(*_TOOL_EXECUTABLES["idf.py"])
        if not exe:
            return "idf.py", None, "ESP-IDF (idf.py) is not installed."
        return "idf.py", [exe, "-C", project.root, "-p", port, "flash"], None

    if ptype == "raw_bin":
        if not port:
            return "esptool", None, "Target device has no serial port."
        exe = find_cli(*_TOOL_EXECUTABLES["esptool"])
        if not exe:
            return "esptool", None, "esptool is not installed."
        if not re.fullmatch(r"0x[0-9a-fA-F]+", flash_offset.strip()):
            return "esptool", None, f"Invalid flash offset: '{flash_offset}'."
        return "esptool", [exe, "--port", port, "write_flash", flash_offset.strip(), project.entry_file], None

    if ptype == "micropython":
        if not port:
            return "mpremote", None, "Target device has no serial port."
        exe = find_cli(*_TOOL_EXECUTABLES["mpremote"])
        if not exe:
            return "mpremote", None, "mpremote is not installed."
        dest = Path(project.entry_file).name
        return "mpremote", [exe, "connect", port, "cp", project.entry_file, f":{dest}"], None

    if ptype in ("uf2_binary", "circuitpython"):
        if not device.drive_path:
            return project.required_tool, None, "Target device has no mounted drive path."
        return project.required_tool, [], None

    return project.required_tool, None, f"Flashing not yet supported for project type '{ptype}'."


def flash_firmware(
    path: str | Path,
    device: DeviceMetadata,
    *,
    confirmed: bool = False,
    fqbn: str | None = None,
    env: str | None = None,
    flash_offset: str = "0x10000",
    capture_boot_log: bool = False,
    timeout: float = 180.0,
) -> FlashResult:
    """
    Flash firmware onto `device`.
    Enforces explicit `confirmed=True` and target compatibility checks.
    """
    target_label = device.port or device.drive_path or device.device_id
    if not confirmed:
        return FlashResult(
            success=False,
            tool="gate",
            target=target_label,
            error="Flashing blocked: explicit user confirmation (confirmed=true) is required.",
        )

    project = detect_firmware_project(path)
    if project is None:
        return FlashResult(
            success=False,
            tool="unknown",
            target=target_label,
            error=f"No recognized firmware project found at '{path}'.",
        )

    compatible, reason = is_project_compatible_with_device(project, device)
    if not compatible:
        return FlashResult(
            success=False,
            tool=project.required_tool,
            target=target_label,
            error=f"Compatibility check failed: {reason}",
        )

    tool_key, cmd, err = build_flash_command(project, device, fqbn=fqbn, env=env, flash_offset=flash_offset)
    if err or cmd is None:
        return FlashResult(
            success=False,
            tool=tool_key,
            target=target_label,
            error=err or "Unable to construct flash command.",
            install_hint=INSTALL_HINTS.get(tool_key),
        )

    # Release any registered serial reader on this port before flashing.
    if device.port:
        hook = _PORT_RELEASE_HOOKS.get(device.port.upper())
        if hook is not None:
            try:
                hook(device.port)
            except Exception:
                logger.debug("Port release hook failed for %s", device.port, exc_info=True)

    # File-copy backends (UF2 / CircuitPython).
    if project.project_type in ("uf2_binary", "circuitpython") and device.drive_path:
        src = Path(project.entry_file)
        dst = Path(device.drive_path) / src.name
        try:
            shutil.copy2(src, dst)
            return FlashResult(
                success=True,
                tool=tool_key,
                target=str(dst),
                stdout=f"Copied {src.name} to {device.drive_path}.",
            )
        except OSError as exc:
            return FlashResult(
                success=False,
                tool=tool_key,
                target=str(dst),
                error=str(exc),
            )

    try:
        res = _run_cmd(cmd, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return FlashResult(
            success=False,
            tool=tool_key,
            target=target_label,
            command=cmd,
            error=str(exc),
        )

    boot_log = ""
    if res.returncode == 0 and capture_boot_log and device.port:
        boot_log = read_serial_snapshot(device.port, duration_s=2.0)

    return FlashResult(
        success=res.returncode == 0,
        tool=tool_key,
        target=target_label,
        command=cmd,
        returncode=res.returncode,
        stdout=res.stdout[-4000:],
        stderr=res.stderr[-4000:],
        error=None if res.returncode == 0 else (res.stderr.strip()[-500:] or f"Exit code {res.returncode}"),
        boot_log=boot_log,
    )

