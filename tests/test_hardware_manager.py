"""Unit tests for universal hardware discovery, metadata probing, firmware detection, and hardware_device tool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from integrations.hardware import (
    DeviceFamily,
    DeviceMetadata,
    DeviceWatcher,
    HardwareRegistry,
    detect_firmware_project,
    flash_firmware,
    format_device_announcement,
    is_project_compatible_with_device,
)
from integrations.hardware.models import BuildResult
from integrations.hardware.probers import (
    deep_probe_device,
    detect_mavlink_frame,
    infer_esp_fqbn,
    parse_arduino_board_list,
    parse_esptool_output,
    parse_st_info_output,
)
from integrations.hardware.vid_pid_db import (
    classify_vid_pid,
    parse_boot_out,
    parse_uf2_info,
    scan_uf2_volumes,
)
from tools.builtins.hardware_tool import execute_hardware_device


def test_classify_vid_pid_all_families() -> None:
    assert classify_vid_pid(0x303A, 0x1001).family == DeviceFamily.ESPRESSIF
    cp210x = classify_vid_pid(0x10C4, 0xEA60)
    assert cp210x.is_bridge is True
    assert cp210x.family == DeviceFamily.GENERIC_USB
    ch340 = classify_vid_pid(0x1A86, 0x7523)
    assert ch340.is_bridge is True
    assert ch340.family == DeviceFamily.GENERIC_USB
    assert classify_vid_pid(0x1209, 0x5740).family == DeviceFamily.FLIGHT_CONTROLLER
    assert classify_vid_pid(0x26AC, 0x0011).family == DeviceFamily.FLIGHT_CONTROLLER
    assert classify_vid_pid(0x2DAE, 0x1016).family == DeviceFamily.FLIGHT_CONTROLLER
    assert classify_vid_pid(0x3162, 0x004B).family == DeviceFamily.FLIGHT_CONTROLLER
    assert classify_vid_pid(0x9999, 0x0002, "ArduPilot Mavlink").family == DeviceFamily.FLIGHT_CONTROLLER
    assert classify_vid_pid(0x2341, 0x0043).fqbn_hint == "arduino:avr:uno"
    assert classify_vid_pid(0x2E8A, 0x0003).family == DeviceFamily.RP2
    assert classify_vid_pid(0x0483, 0xDF11).family == DeviceFamily.STM32
    assert classify_vid_pid(0x0483, 0x374B).family == DeviceFamily.DEBUG_PROBE
    assert classify_vid_pid(0x16C0, 0x0483).family == DeviceFamily.TEENSY
    assert classify_vid_pid(0x1915, 0x521F).family == DeviceFamily.NORDIC
    assert classify_vid_pid(0x239A, 0x80F4).family == DeviceFamily.CIRCUITPYTHON
    assert classify_vid_pid(0x18D1, 0x4EE7).family == DeviceFamily.ANDROID
    assert classify_vid_pid(0x9999, 0x0001, "Unknown Widget").family == DeviceFamily.GENERIC_USB


def test_parse_esptool_and_fqbn() -> None:
    sample = """
    Detecting chip type... ESP32-S3
    Chip is ESP32-S3 (QFN56) (revision v0.2)
    Features: WiFi, BLE, Embedded PSRAM 8MB (AP_3v3)
    Crystal is 40MHz
    MAC: 48:27:e2:11:22:33
    Detected flash size: 16MB
    """
    parsed = parse_esptool_output(sample)
    assert parsed["chip_model"] == "ESP32-S3"
    assert parsed["chip_revision"] == "v0.2"
    assert parsed["mac_address"] == "48:27:e2:11:22:33"
    assert parsed["flash_size"] == "16MB"
    assert parsed["psram_size"] == "8MB"
    assert infer_esp_fqbn(parsed["chip_model"]) == "esp32:esp32:esp32s3"


def test_parse_arduino_board_list_and_st_info() -> None:
    payload = json.dumps({
        "detected_ports": [
            {
                "port": {"address": "COM5"},
                "matching_boards": [{"name": "Arduino Uno", "fqbn": "arduino:avr:uno"}],
            }
        ]
    })
    boards = parse_arduino_board_list(payload)
    assert len(boards) == 1
    assert boards[0]["port"]["address"] == "COM5"

    st_sample = "flash: 524288\nsram: 131072\nchipid: 0x0413\ndescr: F4xx\nserial: 066CFF"
    st = parse_st_info_output(st_sample)
    assert st["flash"] == "524288"
    assert st["chipid"] == "0x0413"


def test_uf2_and_boot_out_scanning(tmp_path: Path) -> None:
    uf2_dir = tmp_path / "RPI-RP2"
    uf2_dir.mkdir()
    (uf2_dir / "INFO_UF2.TXT").write_text(
        "UF2 Bootloader v3.0\nModel: Raspberry Pi RP2\nBoard-ID: RPI-RP2\n",
        encoding="utf-8",
    )
    cp_dir = tmp_path / "CIRCUITPY"
    cp_dir.mkdir()
    (cp_dir / "boot_out.txt").write_text(
        "Adafruit CircuitPython 9.1.0 on 2024-07-10\nBoard ID: raspberry_pi_pico\n",
        encoding="utf-8",
    )

    assert parse_uf2_info((uf2_dir / "INFO_UF2.TXT").read_text())["Board-ID"] == "RPI-RP2"
    assert parse_boot_out((cp_dir / "boot_out.txt").read_text())["Board ID"] == "raspberry_pi_pico"

    vols = scan_uf2_volumes([str(uf2_dir), str(cp_dir)])
    families = {v["family"] for v in vols}
    assert DeviceFamily.RP2 in families
    assert DeviceFamily.CIRCUITPYTHON in families


def test_hardware_registry_preserves_labels_across_port_change(tmp_path: Path) -> None:
    reg_file = tmp_path / "devices.json"
    reg = HardwareRegistry(reg_file)

    dev1 = DeviceMetadata(
        device_id="serial:COM5",
        family=DeviceFamily.ESPRESSIF,
        port="COM5",
        mac_address="aa:bb:cc:dd:ee:ff",
        chip_model="ESP32-D0WD-V3",
    )
    reg.upsert(dev1)
    reg.set_label("COM5", friendly_name="CSI Radar", role="presence-sensor")

    # Same physical board reconnects on COM9
    dev2 = DeviceMetadata(
        device_id="serial:COM9",
        family=DeviceFamily.ESPRESSIF,
        port="COM9",
        mac_address="AA:BB:CC:DD:EE:FF",
    )
    merged = reg.upsert(dev2)
    assert merged.friendly_name == "CSI Radar"
    assert merged.role == "presence-sensor"
    assert merged.port == "COM9"
    assert reg.get("CSI Radar") is not None


def test_firmware_detection_and_compatibility(tmp_path: Path) -> None:
    ino_dir = tmp_path / "CSI"
    ino_dir.mkdir()
    ino_file = ino_dir / "CSI.ino"
    ino_file.write_text("void setup(){} void loop(){}", encoding="utf-8")
    proj_ino = detect_firmware_project(ino_dir)
    assert proj_ino is not None
    assert proj_ino.project_type == "arduino_ino"

    pio_dir = tmp_path / "pio_app"
    pio_dir.mkdir()
    (pio_dir / "platformio.ini").write_text("[env:esp32s3]\nplatform = espressif32\n", encoding="utf-8")
    proj_pio = detect_firmware_project(pio_dir)
    assert proj_pio is not None
    assert proj_pio.detected_targets == ["esp32s3"]

    idf_dir = tmp_path / "idf_app"
    idf_dir.mkdir()
    (idf_dir / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
    (idf_dir / "sdkconfig").write_text("CONFIG_IDF_TARGET=\"esp32\"\n", encoding="utf-8")
    proj_idf = detect_firmware_project(idf_dir)
    assert proj_idf is not None
    assert proj_idf.project_type == "esp_idf"

    arduino_dev = DeviceMetadata(device_id="serial:COM3", family=DeviceFamily.ARDUINO, port="COM3")
    ok, reason = is_project_compatible_with_device(proj_idf, arduino_dev)
    assert ok is False
    assert "Espressif" in reason


def test_hardware_watcher_connect_disconnect_diff(tmp_path: Path) -> None:
    dev = DeviceMetadata(device_id="serial:COM7", family=DeviceFamily.ESPRESSIF, port="COM7", mac_address="11:22:33:44:55:66")
    state: dict[str, list[DeviceMetadata]] = {"devs": [dev]}
    events: list[tuple[str, str]] = []

    watcher = DeviceWatcher(
        registry=HardwareRegistry(tmp_path / "reg.json"),
        auto_deep_probe_idle=False,
        on_connect=lambda d: events.append(("connect", d.stable_key())),
        on_disconnect=lambda d: events.append(("disconnect", d.stable_key())),
        scanner=lambda **_: list(state["devs"]),
    )

    conn, disc = watcher.scan_once()
    assert len(conn) == 1 and disc == []

    # Second scan with same device -> no events
    conn, disc = watcher.scan_once()
    assert conn == [] and disc == []

    # Unplug device
    state["devs"] = []
    conn, disc = watcher.scan_once()
    assert conn == [] and len(disc) == 1
    assert [e[0] for e in events] == ["connect", "disconnect"]


def test_hardware_tool_three_tier_gate(tmp_path: Path) -> None:
    # Tier 3: destructive/efuse operations hard-blocked
    blocked = asyncio.run(execute_hardware_device({"action": "flash_firmware", "firmware_path": "erase_flash", "confirmed": True}))
    assert blocked["success"] is False
    assert blocked["tier"] == 3

    # Tier 2: flash_firmware requires confirmed=true
    needs_confirm = asyncio.run(execute_hardware_device({"action": "flash_firmware", "target": "COM5", "firmware_path": str(tmp_path)}))
    assert needs_confirm["success"] is False
    assert needs_confirm["requires_confirmation"] is True

    # flash_firmware function directly also enforces confirmed=True
    dev = DeviceMetadata(device_id="serial:COM5", family=DeviceFamily.ESPRESSIF, port="COM5")
    res = flash_firmware(tmp_path, dev, confirmed=False)
    assert res.success is False
    assert "confirmation" in (res.error or "").lower()

    # Tier 1: list_tools runs without confirmation
    tools_res = asyncio.run(execute_hardware_device({"action": "list_tools"}))
    assert tools_res["success"] is True
    assert "arduino-cli" in tools_res["tools"]

    # Tier 1: inspect_firmware on a real .ino file
    ino = tmp_path / "demo.ino"
    ino.write_text("void setup(){} void loop(){}", encoding="utf-8")
    with patch("tools.builtins.hardware_tool.probe_all_devices", return_value=[dev]):
        insp = asyncio.run(execute_hardware_device({"action": "inspect_firmware", "firmware_path": str(ino)}))
        assert insp["success"] is True
        assert insp["project"]["project_type"] == "arduino_ino"


def test_proactive_hardware_notifications_on_detect_error_and_result(tmp_path: Path) -> None:
    spoken: list[tuple[str, str]] = []
    ui_logs: list[str] = []
    events: list[dict[str, str]] = []

    class _FakeEngine:
        def queue_speech_turn(self, msg: str, *, priority: str = "normal") -> None:
            spoken.append((priority, msg))

    class _FakeUI:
        def write_log(self, msg: str) -> None:
            ui_logs.append(msg)

    ctx = {
        "session_engine": _FakeEngine(),
        "ui": _FakeUI(),
        "on_task_event": events.append,
    }

    dev = DeviceMetadata(
        device_id="serial:COM5",
        family=DeviceFamily.ESPRESSIF,
        port="COM5",
        chip_model="ESP32-S3",
        mac_address="48:27:e2:11:22:33",
        flash_size="16MB",
        fqbn_hint="esp32:esp32:esp32s3",
    )
    msg = format_device_announcement(dev, event="connected")
    assert "ESP32-S3" in msg
    assert "COM5" in msg
    assert "48:27:e2:11:22:33" in msg
    assert "16MB" in msg
    assert "esp32:esp32:esp32s3" in msg

    watcher = DeviceWatcher(
        registry=HardwareRegistry(tmp_path / "reg.json"),
        context=ctx,
        auto_deep_probe_idle=False,
        scanner=lambda **_: [dev],
    )
    watcher.scan_once()
    assert len(spoken) == 1
    assert "do you want its info?" in spoken[0][1].lower()
    assert any("DONE: [hardware_detect]" in line for line in ui_logs)

    # Compile error & success proactively notified via shared emit_task_event context
    fail_build = BuildResult(
        success=False,
        tool="arduino-cli",
        errors=["arduino-cli is not installed."],
        install_hint="winget install ArduinoSA.CLI",
    )
    with patch("tools.builtins.hardware_tool.compile_firmware", return_value=fail_build):
        res_fail = asyncio.run(
            execute_hardware_device({"action": "compile_firmware", "firmware_path": str(tmp_path / "demo.ino")}, ctx)
        )
    assert res_fail["success"] is False
    assert spoken[-1][0] == "high"
    assert "arduino-cli is not installed." in spoken[-1][1]
    assert "winget install ArduinoSA.CLI" in spoken[-1][1]

    ok_build = BuildResult(success=True, tool="arduino-cli")
    with patch("tools.builtins.hardware_tool.compile_firmware", return_value=ok_build):
        res_ok = asyncio.run(
            execute_hardware_device({"action": "compile_firmware", "firmware_path": str(tmp_path / "demo.ino")}, ctx)
        )
    assert res_ok["success"] is True
    assert "Compiled successfully" in spoken[-1][1]


def test_mavlink_detection_and_bridge_fallback_chain() -> None:
    # Synthetic MAVLink v2 heartbeat header (len=9, incompat=0) + 9 payload bytes + 2 CRC bytes
    mav2 = bytes([0xFD, 0x09, 0x00, 0x00, 0x01, 0x01, 0x01, 0x00, 0x00, 0x00]) + bytes(11)
    assert detect_mavlink_frame(mav2) == "mavlink2"

    # Synthetic MAVLink v1 heartbeat header (len=9) + 9 payload bytes + 2 CRC bytes
    mav1 = bytes([0xFE, 0x09, 0x01, 0x01, 0x01, 0x00]) + bytes(11)
    assert detect_mavlink_frame(mav1) == "mavlink1"
    assert detect_mavlink_frame(b"hello world") is None

    # Generic bridge should try non-resetting probes before esptool/mpremote
    bridge = DeviceMetadata(
        device_id="serial:COM12",
        family=DeviceFamily.GENERIC_USB,
        port="COM12",
        is_bridge=True,
        probe_source="pyserial",
    )

    def _fake_mavlink(m: DeviceMetadata) -> DeviceMetadata:
        m.family = DeviceFamily.FLIGHT_CONTROLLER
        m.probe_source = "mavlink2"
        m.chip_model = "MAVLink Flight Controller (MAVLINK2 @ 115200)"
        return m

    with (
        patch("integrations.hardware.probers.probe_arduino_cli"),
        patch("integrations.hardware.probers.probe_mavlink_or_serial", side_effect=_fake_mavlink) as mock_mav,
        patch("integrations.hardware.probers.probe_esptool") as mock_esp,
    ):
        res = deep_probe_device(bridge)
        assert res.family == DeviceFamily.FLIGHT_CONTROLLER
        assert res.probe_source == "mavlink2"
        assert res.extra["probes_attempted"] == ["arduino-cli", "mavlink_serial"]
        mock_mav.assert_called_once()
        mock_esp.assert_not_called()


