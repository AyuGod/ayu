"""
Audio Hardware Device Enumeration, Probing, and Endpoint Resolution.

Discovers, tests, and resolves audio input (microphones) and output (speakers)
hardware devices across operating system audio subsystems (DirectSound, MME,
WASAPI on Windows; Core Audio on macOS; PulseAudio, PipeWire, ALSA on Linux).
Includes dynamic transport verification to eliminate silent or unresponsive sinks.
"""
from __future__ import annotations

import platform
import re
import sys
import threading
import time
from typing import Any

DEFAULT_LABEL = "System default"
DEFAULT_VALUE = ""

_STREAM_RATES: dict[str, int] = {"input": 16000, "output": 24000}
_HOST_API_PRIORITY: dict[str, tuple[str, ...]] = {
    "Windows": ("directsound", "mme", "wasapi"),
    "Darwin":  ("core audio",),
    "Linux":   ("pulse", "pipewire", "jack", "alsa"),
}

_PSEUDO_DEVICE_PATTERNS: set[str] = {
    "sound mapper", "primary sound", "sysdefault", "default",
    "dmix", "dsnoop", "surround", "samplerate", "speexrate",
    "upmix", "vdownmix", "null",
}

_DEVICE_CACHE: dict[str, list[str]] | None = None
_CACHE_LOCK = threading.Lock()
_SELECTED_API: dict[str, str | None] = {"input": None, "output": None}
_PROBE_CACHE: dict[tuple[str | None, str], bool] = {}
_AUDIO_TAG: str = "[𝙰𝚄𝙳𝙸𝙾]"


def configure_audio_sample_rates(input_rate: int, output_rate: int) -> None:
    """Set the stream sample rates and invalidate cached device inventories."""
    global _DEVICE_CACHE
    _STREAM_RATES["input"] = input_rate
    _STREAM_RATES["output"] = output_rate
    with _CACHE_LOCK:
        _DEVICE_CACHE = None


def is_virtual_or_pseudo_device(device_name: str) -> bool:
    """Identify operating system virtual or loopback alias devices."""
    lowered = device_name.lower()
    return any(pattern in lowered for pattern in _PSEUDO_DEVICE_PATTERNS)


def verify_device_accessible(device_idx: int, direction: str) -> bool:
    """Test whether an audio endpoint can be instantiated at the configured rate."""
    stream = None
    try:
        import sounddevice as sd
        sample_rate = _STREAM_RATES.get(direction, 16000)
        if direction == "input":
            stream = sd.InputStream(
                samplerate=sample_rate, channels=1, dtype="int16",
                blocksize=1024, device=device_idx, callback=lambda *_: None
            )
        else:
            stream = sd.RawOutputStream(
                samplerate=sample_rate, channels=1, dtype="int16",
                blocksize=1024, device=device_idx
            )
        stream.start()
        return True
    except Exception:
        return False
    finally:
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass


def verify_transport_health(device_idx: int, direction: str, host_api_tag: str | None) -> bool:
    """Verify that an audio host API actively delivers or consumes PCM data."""
    cache_key = (host_api_tag, direction)
    if cache_key in _PROBE_CACHE:
        return _PROBE_CACHE[cache_key]

    is_functional = False
    try:
        import sounddevice as sd
        rate = _STREAM_RATES.get(direction, 16000)
        duration_s = 0.6 if direction == "output" else 0.35

        if direction == "output":
            out_stream = sd.RawOutputStream(
                samplerate=rate, channels=1, dtype="int16",
                blocksize=1024, device=device_idx
            )
            out_stream.start()
            start_clock = time.monotonic()
            silent_bytes = bytes(int(rate * duration_s) * 2)
            out_stream.write(silent_bytes)
            elapsed_time = time.monotonic() - start_clock
            out_stream.stop()
            out_stream.close()
            is_functional = elapsed_time > (duration_s * 0.5)
            if not is_functional:
                print(f"{_AUDIO_TAG} output: host API moves no audio in real-time — skipping it")
        else:
            received_frames = [0]

            def _record_cb(indata, frames, *_):
                received_frames[0] += frames

            in_stream = sd.InputStream(
                samplerate=rate, channels=1, dtype="int16",
                blocksize=1024, device=device_idx, callback=_record_cb
            )
            in_stream.start()
            time.sleep(duration_s)
            in_stream.stop()
            in_stream.close()
            is_functional = received_frames[0] > (rate * duration_s * 0.3)
            if not is_functional:
                print(f"{_AUDIO_TAG} input: host API received insufficient frames — skipping it")
    except Exception as exc:
        print(f"{_AUDIO_TAG} {direction} transport probe encountered error: {exc}")
        is_functional = False

    _PROBE_CACHE[cache_key] = is_functional
    return is_functional


def deduplicate_device_display_name(truncated_name: str, all_devices: list) -> str:
    """Find matching full name if host API truncated the label."""
    if len(truncated_name) < 30:
        return truncated_name
    matched_name = truncated_name
    for dev in all_devices:
        candidate = (dev.get("name") or "").strip()
        if len(candidate) > len(matched_name) and candidate.startswith(truncated_name):
            matched_name = candidate
    return matched_name


def scan_hardware_audio_endpoints() -> dict[str, list[str]]:
    """Scan and return validated physical endpoints for input and output (pure non-destructive query)."""
    inventory: dict[str, list[str]] = {"input": [], "output": []}
    try:
        import sounddevice as sd
        raw_devices = list(sd.query_devices())
        try:
            host_apis = [api.get("name", "") for api in sd.query_hostapis()]
        except Exception:
            host_apis = []

        system_name = platform.system()
        preferred_apis = _HOST_API_PRIORITY.get(system_name, ())

        def _collect_for_api(api_filter: str | None, direction: str) -> list[str]:
            channel_key = "max_input_channels" if direction == "input" else "max_output_channels"
            valid_entries: list[str] = []
            seen_names: set[str] = set()

            for dev_info in raw_devices:
                dev_name = (dev_info.get("name") or "").strip()
                if not dev_name or is_virtual_or_pseudo_device(dev_name) or dev_name in seen_names:
                    continue
                if dev_info.get(channel_key, 0) <= 0:
                    continue
                if api_filter is not None:
                    api_idx = dev_info.get("hostapi", -1)
                    api_name = host_apis[api_idx].lower() if api_idx < len(host_apis) else ""
                    if api_filter not in api_name:
                        continue
                seen_names.add(dev_name)
                valid_entries.append(dev_name)
            return valid_entries

        for direction in ("input", "output"):
            candidate_api_list = list(preferred_apis) + [None]
            for target_api in candidate_api_list:
                discovered = _collect_for_api(target_api, direction)
                if not discovered:
                    continue
                _SELECTED_API[direction] = target_api
                inventory[direction] = [
                    deduplicate_device_display_name(name, raw_devices)
                    for name in discovered
                ]
                break

    except Exception as exc:
        print(f"{_AUDIO_TAG} Device scan error: {exc}")

    return inventory


def prefetch_audio_endpoints() -> None:
    """Pre-warm audio device inventory on a background thread."""
    def _worker():
        global _DEVICE_CACHE
        scanned = scan_hardware_audio_endpoints()
        with _CACHE_LOCK:
            _DEVICE_CACHE = scanned
        print(f"{_AUDIO_TAG} Discovery ready: {len(scanned['input'])} in / {len(scanned['output'])} out")

    threading.Thread(target=_worker, daemon=True, name="audio-device-probe").start()


def list_available_audio_devices(kind: str, refresh: bool = False) -> list[str]:
    """Retrieve list of valid device names for specified stream direction."""
    global _DEVICE_CACHE
    with _CACHE_LOCK:
        if refresh:
            _DEVICE_CACHE = None
        cached_inventory = _DEVICE_CACHE

    if cached_inventory is None:
        cached_inventory = scan_hardware_audio_endpoints()
        with _CACHE_LOCK:
            _DEVICE_CACHE = cached_inventory

    return list(cached_inventory.get(kind, []))


def resolve_audio_device_index(name: Any, kind: str):
    """Resolve a configured device name or index to its host sounddevice index."""
    if isinstance(name, int):
        return name
    if isinstance(name, str) and name.isdigit():
        return int(name)
    target_name = (name or "").strip()
    if not target_name or target_name == DEFAULT_LABEL:
        return None

    try:
        import sounddevice as sd
        devices = list(sd.query_devices())
        try:
            apis = [api.get("name", "") for api in sd.query_hostapis()]
        except Exception:
            apis = []

        channel_key = "max_input_channels" if kind == "input" else "max_output_channels"

        def _candidate_stream(api_filter: str | None):
            for idx, dev in enumerate(devices):
                if dev.get(channel_key, 0) <= 0:
                    continue
                if api_filter is not None:
                    hostapi_idx = dev.get("hostapi", -1)
                    api_str = apis[hostapi_idx].lower() if hostapi_idx < len(apis) else ""
                    if api_filter not in api_str:
                        continue
                yield idx, (dev.get("name") or "").strip()

        list_available_audio_devices(kind)
        primary_api = _SELECTED_API.get(kind)
        platform_apis = _HOST_API_PRIORITY.get(platform.system(), ())
        search_orders = (
            ([primary_api] if primary_api is not None else [])
            + [api for api in platform_apis if api != primary_api]
            + [None]
        )

        for api_filter in search_orders:
            prefix_match_idx = None
            for dev_idx, dev_name in _candidate_stream(api_filter):
                if dev_name == target_name:
                    if verify_device_accessible(dev_idx, kind):
                        return dev_idx
                    continue
                if prefix_match_idx is None:
                    if dev_name.startswith(target_name[:24]) or target_name.startswith(dev_name[:24]):
                        if verify_device_accessible(dev_idx, kind):
                            prefix_match_idx = dev_idx

            if prefix_match_idx is not None:
                return prefix_match_idx

        print(f"{_AUDIO_TAG} Target device '{target_name}' unavailable at {_STREAM_RATES.get(kind)} Hz — using default")
        return None
    except Exception as exc:
        print(f"{_AUDIO_TAG} Endpoint resolution error: {exc}")
        return None


def measure_input_peak_level(name: str, seconds: float = 3.0, on_level=None) -> dict:
    """Record input signal from microphone and evaluate amplitude diagnostics."""
    device_idx = resolve_audio_device_index(name, "input")
    max_peak = [0]

    try:
        import numpy as np
        import sounddevice as sd
        rate = _STREAM_RATES.get("input", 16000)

        def _level_callback(indata, frames, time_info, status):
            if len(indata):
                int_data = np.frombuffer(indata, dtype=np.int16)
                current_peak = int(np.max(np.abs(int_data)))
                if current_peak > max_peak[0]:
                    max_peak[0] = current_peak
                if on_level is not None:
                    try:
                        on_level(min(1.0, current_peak / 12000.0))
                    except Exception:
                        pass

        in_stream = sd.RawInputStream(
            samplerate=rate, channels=1, dtype="int16",
            blocksize=int(rate / 20), device=device_idx,
            callback=_level_callback
        )
        with in_stream:
            time.sleep(max(0.5, float(seconds)))

        peak_val = max_peak[0]
    except Exception as exc:
        return {"ok": False, "peak": 0, "level": 0.0, "verdict": f"Input device initialization failed: {exc}"}

    if peak_val < 100:
        verdict_str = "No signal detected. Ensure microphone is unmuted and correctly routed."
    elif peak_val < 1500:
        verdict_str = "Low input level detected. Consider increasing input gain in system settings."
    else:
        verdict_str = "Signal healthy and operating within nominal amplitude ranges."

    return {
        "ok": peak_val >= 1500,
        "peak": peak_val,
        "level": min(1.0, peak_val / 12000.0),
        "verdict": verdict_str,
    }


def play_diagnostic_audio_tone(name: str, seconds: float = 0.6) -> dict:
    """Emit a test audio frequency through the specified output endpoint."""
    device_idx = resolve_audio_device_index(name, "output")
    try:
        import numpy as np
        import sounddevice as sd
        rate = _STREAM_RATES.get("output", 24000)
        timeline = np.linspace(0.0, seconds, int(rate * seconds), endpoint=False)
        tone_signal = (np.sin(2.0 * np.pi * 660.0 * timeline) * 6000.0).astype(np.int16)
        sd.play(tone_signal, samplerate=rate, device=device_idx)
        sd.wait()
    except Exception as exc:
        return {"ok": False, "verdict": f"Playback failed: {exc}"}
    return {"ok": True, "verdict": "Test tone completed."}


def get_windows_endpoint_volume_interface(device_name: str):
    """Retrieve Windows Core Audio volume endpoint for a target device."""
    if platform.system() != "Windows" or not device_name:
        return None
    try:
        from core.com_guard import com_initialized
        from pycaw.pycaw import AudioUtilities
        clean_target = normalize_device_name_string(device_name)
        if not clean_target:
            return None

        exact_match, partial_match = None, None
        with com_initialized():
            devices = AudioUtilities.GetAllDevices()
            try:
                for device_entry in devices:
                    try:
                        if str(getattr(device_entry, "state", "")) != "AudioDeviceState.Active":
                            continue
                        endpoint_vol = device_entry.EndpointVolume
                        if endpoint_vol is None:
                            continue
                        friendly = normalize_device_name_string(getattr(device_entry, "FriendlyName", "") or "")
                        if not friendly:
                            continue

                        if friendly == clean_target:
                            exact_match = endpoint_vol
                            break
                        if partial_match is None and (friendly.startswith(clean_target[:24]) or clean_target.startswith(friendly[:24])):
                            partial_match = endpoint_vol
                    except Exception:
                        continue
            finally:
                devices = None

        return exact_match or partial_match
    except Exception as exc:
        print(f"{_AUDIO_TAG} Core Audio endpoint query error: {exc}")
    return None


def normalize_device_name_string(text: str) -> str:
    """Normalize string for robust device name comparison."""
    return "".join(c for c in (text or "").lower() if c.isalnum())


def get_master_output_volume(name: str = "") -> int | None:
    """Query current output volume level (0-100)."""
    endpoint = get_windows_endpoint_volume_interface(name)
    if endpoint is not None:
        try:
            return max(0, min(100, round(endpoint.GetMasterVolumeLevelScalar() * 100.0)))
        except Exception:
            pass
    try:
        import importlib
        settings_mod: Any = sys.modules.get("actions.computer_settings")
        if settings_mod is None:
            settings_mod = importlib.import_module("actions.computer_settings")
        fn: Any = getattr(settings_mod, "volume_get", None)
        if callable(fn):
            res: Any = fn()
            return int(res) if res is not None else None
        return None
    except Exception:
        return None


def set_master_output_volume(percent: int, name: str = "") -> bool:
    """Adjust output volume level (0-100) on the target audio endpoint."""
    clamped_val = max(0, min(100, percent))
    endpoint = get_windows_endpoint_volume_interface(name)
    if endpoint is not None:
        try:
            endpoint.SetMasterVolumeLevelScalar(clamped_val / 100.0, None)
            return True
        except Exception:
            pass
    try:
        import importlib
        settings_mod: Any = sys.modules.get("actions.computer_settings")
        if settings_mod is None:
            settings_mod = importlib.import_module("actions.computer_settings")
        set_fn: Any = getattr(settings_mod, "volume_set", None)
        get_fn: Any = getattr(settings_mod, "volume_get", None)
        if callable(set_fn):
            set_fn(clamped_val)
            current: Any = get_fn() if callable(get_fn) else None
            return current is None or abs(int(current) - clamped_val) <= 3
        return False
    except Exception:
        return False


HEADPHONE_KEYWORDS: tuple[str, ...] = (
    "headphone",
    "headset",
    "earphone",
    "earbuds",
    "earpiece",
    "buds",
    "airpod",
    "in-ear",
    "iem",
    "hands-free",
    "handset",
    "dongle",
    "wh-1000",
    "wf-1000",
    "freebuds",
    "pixel buds",
    "galaxy buds",
    "bose",
    "beats",
)


def extract_device_hardware_core(name: str | None) -> str:
    """Extracts normalized hardware chip or product descriptor from an OS audio device name."""
    if not name or not isinstance(name, str):
        return ""
    # Extract parenthetical hardware descriptor if present, e.g. "Speakers (AB13X USB Audio)" -> "AB13X USB Audio"
    match = re.search(r"\((.*?)\)", name)
    core = match.group(1).strip() if match else name
    # Strip common direction/channel prefixes
    core = re.sub(
        r"^(speakers|microphone|headset|headphones|output|input|line|audio)\s*[-:]*\s*",
        "",
        core,
        flags=re.IGNORECASE,
    ).strip()
    # Strip leading driver enumeration index e.g. "2- Realtek" -> "Realtek"
    core = re.sub(r"^\d+\s*-\s*", "", core).strip()
    return core.lower()


def is_paired_headset(output_name: str | None, input_name: str | None) -> bool:
    """Dynamically determines if an input and output endpoint belong to the same physical headset/dongle."""
    if not output_name or not input_name:
        return False
    c_out = extract_device_hardware_core(output_name)
    c_in = extract_device_hardware_core(input_name)
    if not c_out or not c_in:
        return False

    generic = {"sound mapper", "primary sound driver", "primary sound capture driver", "default", "sysdefault"}
    if c_out in generic or c_in in generic:
        return False

    # Exact or substring core identity match (e.g. "ab13x usb audio" in both)
    if (c_out in c_in) or (c_in in c_out):
        # A paired hardware unit on USB, Bluetooth, or wireless is definitively a headset/headphone
        usb_or_wireless = any(tag in c_out or tag in c_in for tag in ("usb", "bt", "bluetooth", "wireless", "dongle", "dac", "audio"))
        if usb_or_wireless:
            return True
        # If it's a proprietary device name (not generic realtek internal board), also True
        if "realtek" not in c_out and "intel" not in c_out:
            return True

    return False


def is_headphone_device(
    device_name: str | None = None,
    paired_input: str | None = None,
) -> bool:
    """Checks whether a given device name or paired input indicates headphones or a headset."""
    if not device_name:
        return False

    lower = device_name.lower()
    if any(keyword in lower for keyword in HEADPHONE_KEYWORDS):
        return True

    if paired_input and is_paired_headset(device_name, paired_input):
        return True

    return False


def detect_headphone_in_use(
    selected_output: str | None = None,
    selected_input: str | None = None,
) -> bool:
    """Dynamically detects whether headphones or a headset are currently in use.

    Performs multi-stage hardware inspection:
    1. Direct name keyword check on selected output.
    2. Shared hardware core pairing between selected/default output and input.
    3. Windows Core Audio property store inspection (Endpoint FormFactor & USB descriptor).
    4. Default hardware endpoint correlation via sounddevice.
    """
    cleaned_out = selected_output.strip() if selected_output and selected_output.strip() else None
    if cleaned_out and cleaned_out.lower() in {"default speaker", "system default"}:
        cleaned_out = None

    cleaned_in = selected_input.strip() if selected_input and selected_input.strip() else None
    if cleaned_in and cleaned_in.lower() in {"default microphone", "system default"}:
        cleaned_in = None

    # Step 1: If an output device was explicitly specified, evaluate it directly
    if cleaned_out:
        if is_headphone_device(cleaned_out):
            return True
        if cleaned_in and is_paired_headset(cleaned_out, cleaned_in):
            return True
        return False

    # Step 2: System Default Endpoint - Windows CoreAudio PropertyStore inspection via Pycaw
    if platform.system() == "Windows":
        try:
            from core.com_guard import com_initialized
            friendly = None
            form_factor = None
            desc = None
            bus = ""
            with com_initialized():
                from pycaw.pycaw import AudioUtilities
                speakers = AudioUtilities.GetSpeakers()
                props = None
                try:
                    if speakers is not None:
                        friendly = getattr(speakers, "FriendlyName", None) or str(speakers)
                        props = getattr(speakers, "properties", None) or {}
                        # PKEY_AudioEndpoint_FormFactor: 3 = Headphones, 5 = Headset, 6 = Handset, 1 = Speakers
                        form_factor = props.get("{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E} 0")
                        desc = props.get("{026E516E-B814-414B-83CD-856D6FEF4822} 2") or friendly
                        bus = props.get("{B3F8FA53-0004-438E-9003-51A46E139BFC} 39", "")
                finally:
                    props = None
                    speakers = None

            if friendly and is_headphone_device(friendly):
                return True
            if form_factor in (3, 5, 6):
                return True

            # Correlate USB / Bus descriptor with default capture device
            if ("USB" in str(bus) or "BTHENUM" in str(bus)) and desc:
                target_in = cleaned_in
                if not target_in:
                    try:
                        import sounddevice as sd
                        def_in_idx = sd.default.device[0]
                        if def_in_idx is not None and def_in_idx >= 0:
                            target_in = sd.query_devices(def_in_idx).get("name", "")
                    except Exception:
                        target_in = None
                if target_in and is_paired_headset(desc, target_in):
                    return True
        except Exception:
            pass

    # Step 4: sounddevice default endpoint resolution and correlation
    try:
        import sounddevice as sd
        def_in_idx, def_out_idx = sd.default.device

        resolved_out = cleaned_out
        if not resolved_out and def_out_idx is not None and def_out_idx >= 0:
            dev = sd.query_devices(def_out_idx)
            if isinstance(dev, dict):
                resolved_out = dev.get("name", "")

        resolved_in = cleaned_in
        if not resolved_in and def_in_idx is not None and def_in_idx >= 0:
            dev = sd.query_devices(def_in_idx)
            if isinstance(dev, dict):
                resolved_in = dev.get("name", "")

        if resolved_out and is_headphone_device(resolved_out):
            return True

        if resolved_out and resolved_in and is_paired_headset(resolved_out, resolved_in):
            return True
    except Exception:
        pass

    return False


__all__ = [
    "configure_audio_sample_rates",
    "is_virtual_or_pseudo_device",
    "verify_device_accessible",
    "verify_transport_health",
    "deduplicate_device_display_name",
    "scan_hardware_audio_endpoints",
    "prefetch_audio_endpoints",
    "list_available_audio_devices",
    "resolve_audio_device_index",
    "measure_input_peak_level",
    "play_diagnostic_audio_tone",
    "get_windows_endpoint_volume_interface",
    "normalize_device_name_string",
    "get_master_output_volume",
    "set_master_output_volume",
    "is_headphone_device",
    "detect_headphone_in_use",
    "DEFAULT_LABEL",
    "DEFAULT_VALUE",
]
