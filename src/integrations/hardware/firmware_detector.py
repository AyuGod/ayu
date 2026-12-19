"""
Auto-detect firmware project types and prebuilt binary artifacts
(Arduino .ino, PlatformIO, ESP-IDF, Rust, MicroPython, CircuitPython,
.bin / .hex / .uf2 / .elf) and check target compatibility.
"""

from __future__ import annotations

import re
from pathlib import Path

from integrations.hardware.models import DeviceFamily, DeviceMetadata, FirmwareProject

_PREBUILT_EXTS = {
    ".uf2": ("uf2_binary", "uf2_copy", ["rp2", "espressif", "nordic", "stm32", "circuitpython", "generic_usb"]),
    ".bin": ("raw_bin", "esptool", ["espressif", "stm32", "rp2", "generic_usb"]),
    ".hex": ("intel_hex", "avrdude", ["arduino", "stm32", "nordic", "teensy", "generic_usb"]),
    ".elf": ("elf_binary", "openocd", ["stm32", "rp2", "nordic", "espressif", "generic_usb"]),
}


def _parse_pio_envs(pio_ini: Path) -> list[str]:
    envs: list[str] = []
    try:
        text = pio_ini.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return envs
    for m in re.finditer(r"^\s*\[env:([^\]]+)\]\s*$", text, re.MULTILINE):
        envs.append(m.group(1).strip())
    return envs


def detect_firmware_project(path: str | Path) -> FirmwareProject | None:
    """Inspect a file or directory and return the detected `FirmwareProject`."""
    target = Path(path).expanduser().resolve()
    if not target.exists():
        return None

    if target.is_file():
        ext = target.suffix.lower()
        if ext == ".ino":
            return FirmwareProject(
                root=str(target.parent),
                entry_file=str(target),
                project_type="arduino_ino",
                required_tool="arduino-cli",
                compatible_families=["espressif", "arduino", "rp2", "stm32", "teensy", "nordic"],
            )
        if target.name.lower() == "platformio.ini":
            envs = _parse_pio_envs(target)
            return FirmwareProject(
                root=str(target.parent),
                entry_file=str(target),
                project_type="platformio",
                required_tool="pio",
                compatible_families=["espressif", "arduino", "rp2", "stm32", "teensy", "nordic"],
                detected_targets=envs,
            )
        if target.name.lower() == "code.py":
            return FirmwareProject(
                root=str(target.parent),
                entry_file=str(target),
                project_type="circuitpython",
                required_tool="circuitpython_copy",
                compatible_families=["circuitpython"],
            )
        if ext in _PREBUILT_EXTS:
            ptype, tool, fams = _PREBUILT_EXTS[ext]
            return FirmwareProject(
                root=str(target.parent),
                entry_file=str(target),
                project_type=ptype,
                required_tool=tool,
                compatible_families=list(fams),
            )
        if ext == ".py":
            return FirmwareProject(
                root=str(target.parent),
                entry_file=str(target),
                project_type="micropython",
                required_tool="mpremote",
                compatible_families=["micropython", "espressif", "rp2", "stm32"],
            )
        return None

    # Directory inspection (ordered from most specific to most general).
    pio_ini = target / "platformio.ini"
    if pio_ini.is_file():
        return FirmwareProject(
            root=str(target),
            entry_file=str(pio_ini),
            project_type="platformio",
            required_tool="pio",
            compatible_families=["espressif", "arduino", "rp2", "stm32", "teensy", "nordic"],
            detected_targets=_parse_pio_envs(pio_ini),
        )

    cmake = target / "CMakeLists.txt"
    if cmake.is_file() and (
        (target / "sdkconfig").is_file()
        or (target / "sdkconfig.defaults").is_file()
        or (target / "idf_component.yml").is_file()
    ):
        return FirmwareProject(
            root=str(target),
            entry_file=str(cmake),
            project_type="esp_idf",
            required_tool="idf.py",
            compatible_families=["espressif"],
        )

    cargo = target / "Cargo.toml"
    if cargo.is_file() and (
        (target / "Embed.toml").is_file() or (target / ".cargo" / "config.toml").is_file()
    ):
        return FirmwareProject(
            root=str(target),
            entry_file=str(cargo),
            project_type="rust_embedded",
            required_tool="cargo",
            compatible_families=["espressif", "rp2", "stm32", "nordic"],
        )

    ino_files = sorted(target.glob("*.ino"))
    if ino_files:
        same_name = [f for f in ino_files if f.stem.lower() == target.name.lower()]
        entry = same_name[0] if same_name else ino_files[0]
        return FirmwareProject(
            root=str(target),
            entry_file=str(entry),
            project_type="arduino_ino",
            required_tool="arduino-cli",
            compatible_families=["espressif", "arduino", "rp2", "stm32", "teensy", "nordic"],
        )

    code_py = target / "code.py"
    if code_py.is_file():
        return FirmwareProject(
            root=str(target),
            entry_file=str(code_py),
            project_type="circuitpython",
            required_tool="circuitpython_copy",
            compatible_families=["circuitpython"],
        )

    main_py = target / "main.py"
    if main_py.is_file():
        return FirmwareProject(
            root=str(target),
            entry_file=str(main_py),
            project_type="micropython",
            required_tool="mpremote",
            compatible_families=["micropython", "espressif", "rp2", "stm32"],
        )

    for ext, (ptype, tool, fams) in _PREBUILT_EXTS.items():
        matches = sorted(target.glob(f"*{ext}"))
        if matches:
            return FirmwareProject(
                root=str(target),
                entry_file=str(matches[0]),
                project_type=ptype,
                required_tool=tool,
                compatible_families=list(fams),
            )

    return None


def is_project_compatible_with_device(project: FirmwareProject, device: DeviceMetadata) -> tuple[bool, str]:
    """Validate that a firmware project/binary is compatible with the target device."""
    if device.family == DeviceFamily.ANDROID:
        return False, "Android devices cannot be flashed via microcontroller toolchains (use phone_adb)."
    if device.family == DeviceFamily.DEBUG_PROBE:
        return False, "Target is a debug probe itself; specify the MCU behind it."
    if project.project_type == "esp_idf" and device.family != DeviceFamily.ESPRESSIF:
        return False, f"ESP-IDF firmware only targets Espressif devices, not '{device.family.value}'."
    if project.project_type == "circuitpython" and device.family != DeviceFamily.CIRCUITPYTHON:
        return False, f"CircuitPython code.py requires a CircuitPython drive, not '{device.family.value}'."
    if project.project_type == "uf2_binary" and not device.drive_path:
        return False, "UF2 flashing requires a mounted UF2 bootloader drive (put board into BOOTSEL/UF2 mode)."
    if project.project_type == "intel_hex" and device.family == DeviceFamily.ESPRESSIF:
        return False, "Intel HEX (.hex) is typically for AVR/ARM MCUs, not ESP32."
    if project.compatible_families and device.family.value not in project.compatible_families:
        return False, (
            f"Project type '{project.project_type}' supports {project.compatible_families}, "
            f"not '{device.family.value}'."
        )
    return True, "compatible"

