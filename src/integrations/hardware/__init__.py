"""
Universal microcontroller & USB device discovery, metadata probing,
persistent registry, and permission-gated firmware compile/flash pipeline.
"""

from integrations.hardware.compiler_flasher import (
    compile_firmware,
    flash_firmware,
    list_available_toolchains,
    read_serial_snapshot,
    register_port_release_hook,
    unregister_port_release_hook,
)
from integrations.hardware.firmware_detector import (
    detect_firmware_project,
    is_project_compatible_with_device,
)
from integrations.hardware.models import (
    BuildResult,
    DeviceFamily,
    DeviceMetadata,
    FirmwareProject,
    FlashResult,
)
from integrations.hardware.notifications import format_device_announcement
from integrations.hardware.probers import deep_probe_device, probe_all_devices
from integrations.hardware.registry import DEFAULT_REGISTRY_PATH, HardwareRegistry
from integrations.hardware.watcher import DeviceWatcher

__all__ = [
    "BuildResult",
    "DEFAULT_REGISTRY_PATH",
    "DeviceFamily",
    "DeviceMetadata",
    "DeviceWatcher",
    "FirmwareProject",
    "FlashResult",
    "HardwareRegistry",
    "compile_firmware",
    "deep_probe_device",
    "detect_firmware_project",
    "flash_firmware",
    "format_device_announcement",
    "is_project_compatible_with_device",
    "list_available_toolchains",
    "probe_all_devices",
    "read_serial_snapshot",
    "register_port_release_hook",
    "unregister_port_release_hook",
]

