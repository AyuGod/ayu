"""
Pure metadata formatter for proactive hardware announcements.
Delivery (UI logging, callbacks, debounced non-interrupting speech) is delegated
directly to `tools.registry.task_progress.emit_task_event`.
"""

from __future__ import annotations

from integrations.hardware.models import DeviceMetadata


def format_device_announcement(
    meta: DeviceMetadata,
    *,
    event: str = "connected",
    detailed: bool = True,
) -> str:
    """Build a concise, natural spoken announcement from a device's metadata."""
    display = meta.friendly_name or meta.chip_model or meta.description or meta.family.value
    location = meta.port or meta.drive_path or meta.device_id

    if event == "disconnected":
        return f"{display} on {location} was disconnected."

    if not detailed:
        label = (
            "device"
            if display.lower() in ("generic usb device", "generic_usb", "usb-uart bridge")
            else display
        )
        return f"A {label} is detected on {location}, boss — do you want its info?"

    details: list[str] = []
    if meta.role:
        details.append(f"role {meta.role}")
    if meta.mac_address:
        details.append(f"MAC {meta.mac_address}")
    elif meta.serial_number:
        details.append(f"serial {meta.serial_number}")
    if meta.flash_size:
        details.append(f"{meta.flash_size} flash")
    if meta.psram_size:
        details.append(f"{meta.psram_size} PSRAM")
    if meta.board_id and meta.drive_path:
        details.append(f"board ID {meta.board_id}")
    if meta.fqbn_hint:
        details.append(f"target {meta.fqbn_hint}")
    if meta.last_firmware:
        details.append(f"last firmware {meta.last_firmware}")

    summary = f"Detected {display} ({meta.family.value}) on {location}"
    if details:
        summary += " — " + ", ".join(details)
    summary += "."

    if meta.busy or meta.extra.get("probe_skipped") == "port_busy":
        summary += " Port is currently busy, so deep chip probing was skipped."
    elif meta.extra.get("esptool_note"):
        summary += " Install esptool to read full chip and MAC metadata."
    return summary
