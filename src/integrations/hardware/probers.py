"""
Pluggable, timeout-guarded, read-only device probers for extracting metadata
from connected serial ports, UF2/CircuitPython drives, Espressif chips,
Arduino boards, STM32 probes, MicroPython REPLs, and Windows PnP devices.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from typing import Any

from integrations.hardware.models import DeviceFamily, DeviceMetadata
from integrations.hardware.vid_pid_db import classify_vid_pid, scan_uf2_volumes

logger = logging.getLogger("AYU.Hardware.Probers")

# Common CLI binaries across toolchains.
_ESPTOOL_CANDIDATES = ("esptool", "esptool.py")
_ARDUINO_CLI_CANDIDATES = ("arduino-cli",)
_DFU_UTIL_CANDIDATES = ("dfu-util",)
_ST_INFO_CANDIDATES = ("st-info",)
_MPREMOTE_CANDIDATES = ("mpremote",)

_FQBN_BY_ESP_CHIP: dict[str, str] = {
    "esp32-s3": "esp32:esp32:esp32s3",
    "esp32-s2": "esp32:esp32:esp32s2",
    "esp32-c3": "esp32:esp32:esp32c3",
    "esp32-c6": "esp32:esp32:esp32c6",
    "esp32-h2": "esp32:esp32:esp32h2",
    "esp32-p4": "esp32:esp32:esp32p4",
    "esp8266": "esp8266:esp8266:nodemcuv2",
    "esp32": "esp32:esp32:esp32",
}


def find_cli(*names: str) -> str | None:
    """Return the first matching executable found on PATH."""
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _run_readonly_cmd(args: list[str], timeout: float = 12.0) -> subprocess.CompletedProcess[str] | None:
    """Execute a read-only CLI probe with strict argv (never shell=True)."""
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.debug("Read-only probe command failed (%s): %s", args[:2], exc)
        return None


def infer_esp_fqbn(chip_model: str | None) -> str:
    """Map an esptool chip string to its default Arduino FQBN."""
    low = (chip_model or "").lower()
    for key, fqbn in _FQBN_BY_ESP_CHIP.items():
        if key in low:
            return fqbn
    return "esp32:esp32:esp32"


def parse_esptool_output(text: str) -> dict[str, str]:
    """Parse chip model, revision, features, crystal, MAC, and flash size from esptool output."""
    parsed: dict[str, str] = {}
    raw = text or ""

    m = re.search(r"Detecting chip type\.\.\.\s*([^\r\n]+)", raw)
    if m:
        parsed["chip_model"] = m.group(1).strip()

    m = re.search(r"Chip is\s+([^\r\n]+)", raw)
    if m:
        chip_line = m.group(1).strip()
        parsed["chip_description"] = chip_line
        if "chip_model" not in parsed:
            parsed["chip_model"] = chip_line.split("(")[0].strip()
        rev_m = re.search(r"revision\s+([vV]?[0-9.]+)", chip_line)
        if rev_m:
            parsed["chip_revision"] = rev_m.group(1)

    m = re.search(r"Features:\s*([^\r\n]+)", raw)
    if m:
        parsed["cpu_features"] = m.group(1).strip()

    m = re.search(r"Crystal is\s*([0-9.]+\s*MHz)", raw, re.IGNORECASE)
    if m:
        parsed["crystal_mhz"] = m.group(1).strip()

    m = re.search(r"MAC:\s*([0-9a-fA-F:]{17})", raw)
    if m:
        parsed["mac_address"] = m.group(1).lower()

    m = re.search(r"Detected flash size:\s*([^\r\n]+)", raw)
    if m:
        parsed["flash_size"] = m.group(1).strip()

    m = re.search(r"Embedded PSRAM\s+([^\r\n,()]+)", raw, re.IGNORECASE)
    if m:
        parsed["psram_size"] = m.group(1).strip()

    return parsed


def parse_arduino_board_list(json_text: str) -> list[dict[str, Any]]:
    """Parse `arduino-cli board list --format json` output."""
    try:
        payload = json.loads(json_text or "{}")
    except json.JSONDecodeError:
        return []
    detected = payload.get("detected_ports")
    if isinstance(detected, list):
        return [d for d in detected if isinstance(d, dict)]
    if isinstance(payload, list):
        return [d for d in payload if isinstance(d, dict)]
    return []


def parse_st_info_output(text: str) -> dict[str, str]:
    """Parse key metadata lines from `st-info --probe`."""
    info: dict[str, str] = {}
    for line in (text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip().lower().replace(" ", "_")
            if key in ("flash", "sram", "chipid", "descr", "serial"):
                info[key] = v.strip()
    return info


def is_port_free(port: str) -> bool:
    """Best-effort check whether a COM/serial port can be opened exclusively."""
    try:
        import serial

        with serial.Serial(port=port, baudrate=115200, timeout=0.05):
            return True
    except Exception:
        return False


def discover_serial_devices() -> list[DeviceMetadata]:
    """Passively enumerate USB/serial ports using pyserial."""
    try:
        from serial.tools import list_ports
    except ImportError:
        logger.debug("pyserial not installed; skipping serial port discovery.")
        return []

    devices: list[DeviceMetadata] = []
    for info in list_ports.comports():
        port_name = str(getattr(info, "device", "") or "").strip()
        if not port_name:
            continue
        vid = getattr(info, "vid", None)
        pid = getattr(info, "pid", None)
        desc = getattr(info, "description", None)
        match = classify_vid_pid(vid, pid, desc)
        meta = DeviceMetadata(
            device_id=f"serial:{port_name}",
            family=match.family,
            port=port_name,
            vid=vid,
            pid=pid,
            serial_number=getattr(info, "serial_number", None),
            manufacturer=getattr(info, "manufacturer", None),
            description=desc or match.label,
            hwid=getattr(info, "hwid", None),
            fqbn_hint=match.fqbn_hint,
            probe_source="pyserial",
            is_bridge=match.is_bridge,
        )
        devices.append(meta)
    return devices


def discover_uf2_devices(drive_roots: list[str] | None = None) -> list[DeviceMetadata]:
    """Passively enumerate mounted UF2 bootloader and CircuitPython drives."""
    devices: list[DeviceMetadata] = []
    for vol in scan_uf2_volumes(drive_roots=drive_roots):
        drive = str(vol["drive_path"])
        family = vol["family"]
        meta = DeviceMetadata(
            device_id=f"uf2:{drive}",
            family=family,
            drive_path=drive,
            description=vol.get("model") or ("CircuitPython Drive" if vol["kind"] == "circuitpython" else "UF2 Bootloader"),
            chip_model=vol.get("model"),
            board_id=vol.get("board_id"),
            bootloader_info=vol.get("bootloader_info"),
            probe_source="uf2" if vol["kind"] == "uf2" else "circuitpython",
            extra=dict(vol.get("extra") or {}),
        )
        devices.append(meta)
    return devices


def discover_pnp_usb_devices() -> list[DeviceMetadata]:
    """
    Query Windows PnP (`Win32_PnPEntity`) for non-serial USB devices / debug probes.
    Returns empty list on non-Windows or if PowerShell query fails.
    """
    if os.name != "nt":
        return []
    ps_cmd = (
        "Get-CimInstance Win32_PnPEntity | "
        "Where-Object { $_.PNPDeviceID -like 'USB\\VID_*' } | "
        "Select-Object -First 40 Name,Manufacturer,PNPDeviceID,Status | "
        "ConvertTo-Json -Compress"
    )
    res = _run_readonly_cmd(["powershell", "-NoProfile", "-Command", ps_cmd], timeout=8.0)
    if res is None or res.returncode != 0 or not res.stdout.strip():
        return []

    try:
        raw = json.loads(res.stdout)
    except json.JSONDecodeError:
        return []
    items = raw if isinstance(raw, list) else [raw]

    devices: list[DeviceMetadata] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        pnp_id = str(item.get("PNPDeviceID") or "")
        name = str(item.get("Name") or "")
        m = re.search(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})", pnp_id)
        vid = int(m.group(1), 16) if m else None
        pid = int(m.group(2), 16) if m else None
        match = classify_vid_pid(vid, pid, name)
        # Only surface recognized MCU/probe/bridge/Android devices from general PnP scan.
        if match.family == DeviceFamily.GENERIC_USB:
            continue
        devices.append(
            DeviceMetadata(
                device_id=f"pnp:{pnp_id}",
                family=match.family,
                vid=vid,
                pid=pid,
                manufacturer=item.get("Manufacturer"),
                description=name or match.label,
                hwid=pnp_id,
                fqbn_hint=match.fqbn_hint,
                probe_source="win32_pnp",
                is_bridge=match.is_bridge,
                extra={"status": item.get("Status")},
            )
        )
    return devices


def probe_esptool(meta: DeviceMetadata) -> DeviceMetadata:
    """Enrich an Espressif/bridge serial device with read-only `esptool` chip/flash metadata."""
    if not meta.port:
        return meta
    exe = find_cli(*_ESPTOOL_CANDIDATES)
    if not exe:
        meta.extra["esptool_note"] = "esptool not installed (pip install esptool)"
        return meta
    if not is_port_free(meta.port):
        meta.busy = True
        meta.extra["probe_skipped"] = "port_busy"
        return meta

    chip_res = _run_readonly_cmd([exe, "--port", meta.port, "--after", "no_reset", "chip_id"], timeout=10.0)
    flash_res = _run_readonly_cmd([exe, "--port", meta.port, "--after", "no_reset", "flash_id"], timeout=10.0)
    combined = "\n".join(
        part
        for part in (
            chip_res.stdout if chip_res else "",
            chip_res.stderr if chip_res else "",
            flash_res.stdout if flash_res else "",
            flash_res.stderr if flash_res else "",
        )
        if part
    )
    parsed = parse_esptool_output(combined)
    if not parsed:
        return meta

    meta.family = DeviceFamily.ESPRESSIF
    meta.chip_model = parsed.get("chip_model") or meta.chip_model
    meta.chip_revision = parsed.get("chip_revision") or meta.chip_revision
    meta.cpu_features = parsed.get("cpu_features") or meta.cpu_features
    meta.crystal_mhz = parsed.get("crystal_mhz") or meta.crystal_mhz
    meta.mac_address = parsed.get("mac_address") or meta.mac_address
    meta.flash_size = parsed.get("flash_size") or meta.flash_size
    meta.psram_size = parsed.get("psram_size") or meta.psram_size
    meta.fqbn_hint = infer_esp_fqbn(meta.chip_model)
    meta.probe_source = "esptool"
    meta.extra["esptool"] = parsed
    return meta


def probe_arduino_cli(devices: list[DeviceMetadata]) -> None:
    """Enrich matching serial devices using `arduino-cli board list --format json`."""
    exe = find_cli(*_ARDUINO_CLI_CANDIDATES)
    if not exe:
        return
    res = _run_readonly_cmd([exe, "board", "list", "--format", "json"], timeout=10.0)
    if res is None or res.returncode != 0:
        return
    entries = parse_arduino_board_list(res.stdout)
    by_port = {d.port.upper(): d for d in devices if d.port}
    for entry in entries:
        port_info = entry.get("port") or {}
        addr = str(port_info.get("address") or "").upper()
        if addr not in by_port:
            continue
        target = by_port[addr]
        matching = entry.get("matching_boards") or []
        if matching and isinstance(matching[0], dict):
            target.fqbn_hint = target.fqbn_hint or matching[0].get("fqbn")
            board_name = matching[0].get("name")
            if board_name and not target.chip_model:
                target.chip_model = str(board_name)
            if target.probe_source == "pyserial":
                target.probe_source = "arduino-cli"


def probe_st_info(meta: DeviceMetadata) -> DeviceMetadata:
    """Enrich STM32 / ST-Link probe metadata via `st-info --probe` if installed."""
    exe = find_cli(*_ST_INFO_CANDIDATES)
    if not exe:
        return meta
    res = _run_readonly_cmd([exe, "--probe"], timeout=8.0)
    if res is None or res.returncode != 0:
        return meta
    parsed = parse_st_info_output(res.stdout)
    if parsed:
        meta.chip_model = parsed.get("descr") or meta.chip_model
        meta.flash_size = parsed.get("flash") or meta.flash_size
        meta.serial_number = parsed.get("serial") or meta.serial_number
        meta.probe_source = "st-info"
        meta.extra["st_info"] = parsed
    return meta


def probe_micropython(meta: DeviceMetadata) -> DeviceMetadata:
    """Optionally probe a MicroPython board via `mpremote` when installed and port is free."""
    if not meta.port:
        return meta
    exe = find_cli(*_MPREMOTE_CANDIDATES)
    if not exe or not is_port_free(meta.port):
        return meta
    res = _run_readonly_cmd(
        [exe, "connect", meta.port, "exec", "import sys; print(sys.implementation); print(sys.platform)"],
        timeout=8.0,
    )
    if res is not None and res.returncode == 0 and res.stdout.strip():
        meta.extra["micropython"] = res.stdout.strip()
        meta.family = DeviceFamily.MICROPYTHON
        meta.probe_source = "mpremote"
    return meta


def detect_mavlink_frame(data: bytes) -> str | None:
    """Inspect raw serial bytes for a plausible MAVLink v1 (0xFE) or v2 (0xFD) frame."""
    if not data:
        return None
    n = len(data)
    # Look for MAVLink v2 header: 0xFD, payload_len, incompat_flags, compat_flags, seq, sysid, compid, msgid[3]
    for i in range(max(0, n - 11)):
        if data[i] == 0xFD:
            plen = data[i + 1]
            incompat = data[i + 2]
            if incompat in (0x00, 0x01) and (i + 12 + plen) <= n:
                return "mavlink2"
    # Look for MAVLink v1 header: 0xFE, payload_len, seq, sysid, compid, msgid
    for i in range(max(0, n - 7)):
        if data[i] == 0xFE:
            plen = data[i + 1]
            if (i + 8 + plen) <= n:
                return "mavlink1"
    return None


def probe_mavlink_or_serial(meta: DeviceMetadata, *, timeout_s: float = 1.0) -> DeviceMetadata:
    """Passively listen for MAVLink heartbeats or recognizable boot banners without resetting the device."""
    if not meta.port:
        return meta
    try:
        import serial
    except ImportError:
        return meta
    if not is_port_free(meta.port):
        meta.busy = True
        meta.extra["probe_skipped"] = "port_busy"
        return meta

    for baud in (115200, 57600):
        buf = bytearray()
        try:
            with serial.Serial(
                port=meta.port,
                baudrate=baud,
                timeout=0.2,
                dsrdtr=False,
                rtscts=False,
            ) as ser:
                import time

                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline and len(buf) < 1024:
                    chunk = ser.read(256)
                    if chunk:
                        buf.extend(chunk)
                        if detect_mavlink_frame(bytes(buf)):
                            break
        except Exception as exc:
            logger.debug("Passive serial probe failed on %s @ %d: %s", meta.port, baud, exc)
            continue

        if not buf:
            continue

        raw = bytes(buf)
        mav_ver = detect_mavlink_frame(raw)
        if mav_ver:
            meta.family = DeviceFamily.FLIGHT_CONTROLLER
            meta.probe_source = mav_ver
            meta.extra["mavlink"] = {"version": mav_ver, "baudrate": baud}
            if not meta.chip_model:
                meta.chip_model = f"MAVLink Flight Controller ({mav_ver.upper()} @ {baud})"
            return meta

        text = raw.decode("utf-8", errors="ignore").lower()
        if any(k in text for k in ("ardupilot", "arducopter", "arduplane", "ardurover", "chibios", "px4")):
            meta.family = DeviceFamily.FLIGHT_CONTROLLER
            meta.probe_source = "serial_banner"
            meta.extra["serial_banner"] = raw.decode("utf-8", errors="ignore").strip()[:240]
            if not meta.chip_model:
                meta.chip_model = "ArduPilot / PX4 Flight Controller"
            return meta
        if "micropython" in text:
            meta.family = DeviceFamily.MICROPYTHON
            meta.probe_source = "serial_banner"
            meta.extra["serial_banner"] = raw.decode("utf-8", errors="ignore").strip()[:240]
            return meta
        if "circuitpython" in text:
            meta.family = DeviceFamily.CIRCUITPYTHON
            meta.probe_source = "serial_banner"
            meta.extra["serial_banner"] = raw.decode("utf-8", errors="ignore").strip()[:240]
            return meta

    return meta


def probe_dfu_util(meta: DeviceMetadata) -> DeviceMetadata:
    """Passively inspect connected DFU bootloaders via `dfu-util -l` if installed."""
    exe = find_cli(*_DFU_UTIL_CANDIDATES)
    if not exe:
        return meta
    res = _run_readonly_cmd([exe, "-l"], timeout=8.0)
    if res is None or res.returncode != 0 or not res.stdout.strip():
        return meta
    lines = [ln.strip() for ln in res.stdout.splitlines() if "Found DFU:" in ln]
    if not lines:
        return meta
    meta.extra["dfu_devices"] = lines
    vid_pid = (meta.vid_pid or "").lower()
    if vid_pid and any(vid_pid in ln.lower() for ln in lines):
        meta.probe_source = "dfu-util"
        if meta.family == DeviceFamily.GENERIC_USB:
            meta.family = DeviceFamily.STM32
    return meta


def deep_probe_device(meta: DeviceMetadata) -> DeviceMetadata:
    """
    Run a multi-step read-only deep probe for a single device.
    For native VID:PID matches, runs that family's prober first.
    For generic USB-UART bridges or unknown serial ports, tries passive
    non-resetting checks before falling back to active chip probes.
    """
    attempted: list[str] = []

    def _record(name: str) -> None:
        if name not in attempted:
            attempted.append(name)
        meta.extra["probes_attempted"] = list(attempted)

    def _identified(prev_source: str, m: DeviceMetadata) -> bool:
        return m.probe_source != prev_source and m.probe_source not in ("pyserial", "passive", "win32_pnp")

    # 1. Native flight controller (ArduPilot / Pixhawk / CubePilot / Holybro)
    if meta.family == DeviceFamily.FLIGHT_CONTROLLER:
        if meta.port:
            _record("mavlink_serial")
            meta = probe_mavlink_or_serial(meta)
        return meta

    # 2. Native Espressif USB (not an ambiguous USB-UART bridge)
    if meta.family == DeviceFamily.ESPRESSIF and not meta.is_bridge:
        _record("esptool")
        return probe_esptool(meta)

    # 3. STM32 / Debug Probe
    if meta.family in (DeviceFamily.STM32, DeviceFamily.DEBUG_PROBE):
        desc_l = (meta.description or "").lower()
        if "st-link" in desc_l or meta.family == DeviceFamily.DEBUG_PROBE:
            _record("st-info")
            prev = meta.probe_source
            meta = probe_st_info(meta)
            if _identified(prev, meta):
                return meta
        _record("dfu-util")
        prev = meta.probe_source
        meta = probe_dfu_util(meta)
        if _identified(prev, meta):
            return meta
        if meta.port:
            # Many ArduPilot/PX4 boards enumerate as STM32 Virtual COM Port (0483:5740)
            _record("mavlink_serial")
            meta = probe_mavlink_or_serial(meta)
        return meta

    # 4. Known MicroPython port
    if meta.family == DeviceFamily.MICROPYTHON and meta.port:
        _record("mpremote")
        return probe_micropython(meta)

    # 5. Generic USB-UART bridge or unknown serial port:
    #    run non-resetting checks first, then active chip probes.
    if meta.port and (meta.is_bridge or meta.family == DeviceFamily.GENERIC_USB):
        _record("arduino-cli")
        probe_arduino_cli([meta])
        if meta.probe_source == "arduino-cli":
            return meta

        _record("mavlink_serial")
        prev = meta.probe_source
        meta = probe_mavlink_or_serial(meta)
        if meta.busy or _identified(prev, meta):
            return meta

        _record("esptool")
        prev = meta.probe_source
        meta = probe_esptool(meta)
        if meta.busy or _identified(prev, meta):
            return meta

        _record("mpremote")
        prev = meta.probe_source
        meta = probe_micropython(meta)
        if _identified(prev, meta):
            return meta

    return meta


def probe_all_devices(
    *,
    deep: bool = False,
    include_pnp: bool = True,
    drive_roots: list[str] | None = None,
) -> list[DeviceMetadata]:
    """
    Discover all connected microcontrollers and recognized USB devices.
    When `deep=False` (default), only passive non-resetting probes run.
    """
    devices: list[DeviceMetadata] = []
    devices.extend(discover_serial_devices())
    devices.extend(discover_uf2_devices(drive_roots=drive_roots))

    if include_pnp:
        seen_vid_pids = {d.vid_pid for d in devices if d.vid_pid}
        for pnp_dev in discover_pnp_usb_devices():
            # Avoid duplicating devices already represented by a serial port.
            if pnp_dev.vid_pid and pnp_dev.vid_pid in seen_vid_pids:
                continue
            devices.append(pnp_dev)

    probe_arduino_cli(devices)

    if deep:
        for i, dev in enumerate(devices):
            devices[i] = deep_probe_device(dev)

    return devices
