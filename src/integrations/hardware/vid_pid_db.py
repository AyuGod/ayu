"""
USB VID:PID lookup database and Windows UF2 mass-storage volume scanner
for classifying connected microcontrollers, debug probes, and USB bridges.
"""

from __future__ import annotations

import os
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from integrations.hardware.models import DeviceFamily


@dataclass(frozen=True)
class VidPidMatch:
    family: DeviceFamily
    label: str
    is_bridge: bool = False
    fqbn_hint: str | None = None


# Exact (VID, PID) matches take priority over VID-only fallbacks.
EXACT_VID_PID_DB: dict[tuple[int, int], VidPidMatch] = {
    # Espressif native USB (JTAG/CDC)
    (0x303A, 0x1001): VidPidMatch(DeviceFamily.ESPRESSIF, "ESP32 USB JTAG/Serial", fqbn_hint="esp32:esp32:esp32s3"),
    (0x303A, 0x0002): VidPidMatch(DeviceFamily.ESPRESSIF, "ESP32-S2 USB", fqbn_hint="esp32:esp32:esp32s2"),
    (0x303A, 0x0009): VidPidMatch(DeviceFamily.ESPRESSIF, "ESP32-S3 USB", fqbn_hint="esp32:esp32:esp32s3"),
    # Common USB-UART bridges (can host ESP32, ArduPilot telemetry, Arduino, STM32, etc.)
    (0x10C4, 0xEA60): VidPidMatch(DeviceFamily.GENERIC_USB, "Silicon Labs CP210x Bridge", is_bridge=True),
    (0x10C4, 0xEA70): VidPidMatch(DeviceFamily.GENERIC_USB, "Silicon Labs CP2105 Dual Bridge", is_bridge=True),
    (0x1A86, 0x7523): VidPidMatch(DeviceFamily.GENERIC_USB, "QinHeng CH340 USB-Serial", is_bridge=True),
    (0x1A86, 0x55D4): VidPidMatch(DeviceFamily.GENERIC_USB, "QinHeng CH9102 USB-Serial", is_bridge=True),
    (0x1A86, 0x7522): VidPidMatch(DeviceFamily.GENERIC_USB, "QinHeng CH340K USB-Serial", is_bridge=True),
    (0x0403, 0x6001): VidPidMatch(DeviceFamily.GENERIC_USB, "FTDI FT232R USB-UART", is_bridge=True),
    (0x0403, 0x6010): VidPidMatch(DeviceFamily.GENERIC_USB, "FTDI FT2232 Dual UART/JTAG", is_bridge=True),
    (0x0403, 0x6014): VidPidMatch(DeviceFamily.GENERIC_USB, "FTDI FT232H USB-UART/JTAG", is_bridge=True),
    # ArduPilot / ChibiOS / Pixhawk / Flight Controllers
    (0x1209, 0x5740): VidPidMatch(DeviceFamily.FLIGHT_CONTROLLER, "ArduPilot ChibiOS (MAVLink)"),
    (0x1209, 0x5741): VidPidMatch(DeviceFamily.FLIGHT_CONTROLLER, "ArduPilot ChibiOS (Single CDC)"),
    # Arduino specific common boards
    (0x2341, 0x0043): VidPidMatch(DeviceFamily.ARDUINO, "Arduino Uno", fqbn_hint="arduino:avr:uno"),
    (0x2341, 0x0042): VidPidMatch(DeviceFamily.ARDUINO, "Arduino Mega 2560", fqbn_hint="arduino:avr:mega"),
    (0x2341, 0x8036): VidPidMatch(DeviceFamily.ARDUINO, "Arduino Leonardo", fqbn_hint="arduino:avr:leonardo"),
    (0x2341, 0x8037): VidPidMatch(DeviceFamily.ARDUINO, "Arduino Micro", fqbn_hint="arduino:avr:micro"),
    (0x2341, 0x0069): VidPidMatch(DeviceFamily.ARDUINO, "Arduino Uno R4 Minima", fqbn_hint="arduino:renesas_uno:minima"),
    (0x2341, 0x1002): VidPidMatch(DeviceFamily.ARDUINO, "Arduino Uno R4 WiFi", fqbn_hint="arduino:renesas_uno:unor4wifi"),
    # Raspberry Pi RP2040 / RP2350
    (0x2E8A, 0x0003): VidPidMatch(DeviceFamily.RP2, "RP2040 Bootloader (UF2)", fqbn_hint="rp2040:rp2040:rpipico"),
    (0x2E8A, 0x0005): VidPidMatch(DeviceFamily.MICROPYTHON, "Raspberry Pi Pico (MicroPython)", fqbn_hint="rp2040:rp2040:rpipico"),
    (0x2E8A, 0x000A): VidPidMatch(DeviceFamily.RP2, "Raspberry Pi Pico (CDC)", fqbn_hint="rp2040:rp2040:rpipico"),
    (0x2E8A, 0x000C): VidPidMatch(DeviceFamily.DEBUG_PROBE, "Raspberry Pi Picoprobe"),
    (0x2E8A, 0x000F): VidPidMatch(DeviceFamily.RP2, "RP2350 Bootloader (UF2)", fqbn_hint="rp2040:rp2040:rpipico2"),
    # STMicroelectronics STM32 & ST-Link
    (0x0483, 0x3748): VidPidMatch(DeviceFamily.DEBUG_PROBE, "ST-Link V2"),
    (0x0483, 0x374B): VidPidMatch(DeviceFamily.DEBUG_PROBE, "ST-Link V2-1"),
    (0x0483, 0x374E): VidPidMatch(DeviceFamily.DEBUG_PROBE, "ST-Link V3"),
    (0x0483, 0xDF11): VidPidMatch(DeviceFamily.STM32, "STM32 DFU Bootloader"),
    (0x0483, 0x5740): VidPidMatch(DeviceFamily.STM32, "STM32 Virtual COM Port"),
    # Teensy
    (0x16C0, 0x0483): VidPidMatch(DeviceFamily.TEENSY, "Teensy USB Serial"),
    (0x16C0, 0x0478): VidPidMatch(DeviceFamily.TEENSY, "Teensy HalfKay Bootloader"),
    # Debug probes
    (0x0D28, 0x0204): VidPidMatch(DeviceFamily.DEBUG_PROBE, "ARM CMSIS-DAP / DAPLink"),
}

# Vendor-level fallback matches.
VENDOR_VID_DB: dict[int, VidPidMatch] = {
    0x303A: VidPidMatch(DeviceFamily.ESPRESSIF, "Espressif Native USB"),
    0x2341: VidPidMatch(DeviceFamily.ARDUINO, "Arduino"),
    0x2A03: VidPidMatch(DeviceFamily.ARDUINO, "Arduino.org"),
    0x1B4F: VidPidMatch(DeviceFamily.ARDUINO, "SparkFun"),
    0x2E8A: VidPidMatch(DeviceFamily.RP2, "Raspberry Pi RP2040/RP2350"),
    0x0483: VidPidMatch(DeviceFamily.STM32, "STMicroelectronics"),
    0x16C0: VidPidMatch(DeviceFamily.TEENSY, "PJRC Teensy"),
    0x1915: VidPidMatch(DeviceFamily.NORDIC, "Nordic Semiconductor"),
    0x239A: VidPidMatch(DeviceFamily.CIRCUITPYTHON, "Adafruit Board"),
    0x1366: VidPidMatch(DeviceFamily.DEBUG_PROBE, "SEGGER J-Link"),
    0x0D28: VidPidMatch(DeviceFamily.DEBUG_PROBE, "ARM Mbed / CMSIS-DAP"),
    0x26AC: VidPidMatch(DeviceFamily.FLIGHT_CONTROLLER, "3DR / Pixhawk Flight Controller"),
    0x2DAE: VidPidMatch(DeviceFamily.FLIGHT_CONTROLLER, "CubePilot Flight Controller"),
    0x3162: VidPidMatch(DeviceFamily.FLIGHT_CONTROLLER, "Holybro Flight Controller"),
    0x18D1: VidPidMatch(DeviceFamily.ANDROID, "Google Android / ADB"),
}


def classify_vid_pid(vid: int | None, pid: int | None, description: str | None = None) -> VidPidMatch:
    """Classify a USB device from its VID, PID, and optional description text."""
    if vid is not None and pid is not None:
        exact = EXACT_VID_PID_DB.get((vid, pid))
        if exact is not None:
            return exact
    if vid is not None:
        vendor = VENDOR_VID_DB.get(vid)
        if vendor is not None:
            return vendor

    desc_l = (description or "").lower()
    if any(k in desc_l for k in ("ardupilot", "pixhawk", "cubepilot", "fmu", "mavlink", "chibios", "px4", "flight controller", "autopilot")):
        return VidPidMatch(DeviceFamily.FLIGHT_CONTROLLER, description or "Flight Controller")
    if "esp32" in desc_l or "esp8266" in desc_l:
        return VidPidMatch(DeviceFamily.ESPRESSIF, description or "Espressif Device")
    if "arduino" in desc_l:
        return VidPidMatch(DeviceFamily.ARDUINO, description or "Arduino Device")
    if "rp2040" in desc_l or "rp2350" in desc_l or "pico" in desc_l:
        return VidPidMatch(DeviceFamily.RP2, description or "RP2040/RP2350 Device")
    if "stm32" in desc_l:
        return VidPidMatch(DeviceFamily.STM32, description or "STM32 Device")
    if "teensy" in desc_l:
        return VidPidMatch(DeviceFamily.TEENSY, description or "Teensy Device")
    if "nordic" in desc_l or "nrf5" in desc_l:
        return VidPidMatch(DeviceFamily.NORDIC, description or "Nordic nRF Device")
    if "circuitpython" in desc_l:
        return VidPidMatch(DeviceFamily.CIRCUITPYTHON, description or "CircuitPython Device")
    if "micropython" in desc_l:
        return VidPidMatch(DeviceFamily.MICROPYTHON, description or "MicroPython Device")
    if "j-link" in desc_l or "st-link" in desc_l or "cmsis-dap" in desc_l or "daplink" in desc_l:
        return VidPidMatch(DeviceFamily.DEBUG_PROBE, description or "Debug Probe")
    if "cp210" in desc_l or "ch340" in desc_l or "ch9102" in desc_l or "ftdi" in desc_l:
        return VidPidMatch(DeviceFamily.GENERIC_USB, description or "USB-UART Bridge", is_bridge=True)
    return VidPidMatch(DeviceFamily.GENERIC_USB, description or "Generic USB Device")


def parse_uf2_info(text: str) -> dict[str, str]:
    """Parse key-value pairs from a UF2 drive's INFO_UF2.TXT file."""
    info: dict[str, str] = {}
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if ":" in line:
            key, val = line.split(":", 1)
            info[key.strip()] = val.strip()
        elif "header" not in info:
            info["header"] = line
    return info


def parse_boot_out(text: str) -> dict[str, str]:
    """Parse CircuitPython's boot_out.txt metadata."""
    info: dict[str, str] = {}
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if lines:
        info["banner"] = lines[0]
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            info[k.strip()] = v.strip()
    return info


def scan_uf2_volumes(drive_roots: list[str] | None = None) -> list[dict[str, Any]]:
    """
    Scan mounted drives for UF2 bootloaders (`INFO_UF2.TXT`) or
    CircuitPython drives (`boot_out.txt`).
    """
    candidates: list[Path] = []
    if drive_roots is not None:
        candidates = [Path(r) for r in drive_roots]
    elif os.name == "nt":
        for letter in string.ascii_uppercase:
            if letter in ("A", "B", "C"):
                continue
            p = Path(f"{letter}:\\")
            if p.exists():
                candidates.append(p)
    else:
        for base in (Path("/media"), Path("/mnt"), Path("/Volumes")):
            if base.exists():
                candidates.extend(p for p in base.iterdir() if p.is_dir())

    found: list[dict[str, Any]] = []
    for root in candidates:
        try:
            uf2_file = root / "INFO_UF2.TXT"
            boot_out = root / "boot_out.txt"
            if uf2_file.is_file():
                raw = uf2_file.read_text(encoding="utf-8", errors="ignore")
                info = parse_uf2_info(raw)
                board_id = info.get("Board-ID") or ""
                model = info.get("Model") or ""
                combined = f"{model} {board_id}".lower()
                if "rp2" in combined or "pico" in combined:
                    family = DeviceFamily.RP2
                elif "esp32" in combined:
                    family = DeviceFamily.ESPRESSIF
                elif "nrf5" in combined:
                    family = DeviceFamily.NORDIC
                elif "stm32" in combined:
                    family = DeviceFamily.STM32
                else:
                    family = DeviceFamily.GENERIC_USB
                found.append({
                    "drive_path": str(root),
                    "kind": "uf2",
                    "family": family,
                    "model": model or None,
                    "board_id": board_id or None,
                    "bootloader_info": info.get("header") or raw.splitlines()[0].strip() if raw.strip() else None,
                    "extra": info,
                })
            elif boot_out.is_file():
                raw = boot_out.read_text(encoding="utf-8", errors="ignore")
                info = parse_boot_out(raw)
                found.append({
                    "drive_path": str(root),
                    "kind": "circuitpython",
                    "family": DeviceFamily.CIRCUITPYTHON,
                    "model": info.get("banner") or "CircuitPython Drive",
                    "board_id": info.get("Board ID") or None,
                    "bootloader_info": info.get("banner") or None,
                    "extra": info,
                })
        except OSError:
            continue
    return found
