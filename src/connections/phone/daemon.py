"""
Always-On Android ADB Auto-Connect Daemon, Notification Diff Loop & HMAC HTTP Ingress.
═══════════════════════════════════════════════════════════════════════════════════════
1. Auto-discovers and connects your Android phone when it enters PC Wi-Fi / BT range
   (via `adb mdns services`, static `<ip>:5555`, and optional Windows Bluetooth check).
2. Auto-promotes initial USB or ephemeral Wireless-Debugging connections to `adb tcpip 5555`
   so ADB survives Android Wi-Fi off/on toggles without re-pairing.
3. Polls `dumpsys notification --noredact` while connected and feeds `POSTED` /
   `MOBILE_DISMISSED` `MobileNotificationEnvelope` events into `PhoneBridge`.
4. Optionally hosts a local HMAC-SHA256 HTTP ingress (`POST /phone/envelope`) backed by
   `BridgeValidator` so notifications survive even phone reboots.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from connections.phone.phone_bridge import BridgeError, BridgeValidator, PhoneBridge

logger = logging.getLogger("AYU.Connections.Phone.Daemon")

_IGNORED_NOTIF_PKGS: frozenset[str] = frozenset({
    "android",
    "com.android.systemui",
    "com.android.providers.downloads",
    "com.android.vending",
    "com.google.android.gms",
    "com.android.settings",
    "com.android.shell",
    "com.google.android.aicore",
    "com.samsung.android.aiservice",
})

_RE_NOTIF_RECORD = re.compile(r"NotificationRecord\([^)]*?pkg=([^\s)]+)[^)]*?key=([^\s)]+)")
_RE_TITLE = re.compile(r"android\.title=(?:(?:(?:Spannable|Spanned)?String|CharSequence)\s*(\()?)?([^\r\n]+)")
_RE_TEXT = re.compile(r"android\.text=(?:(?:(?:Spannable|Spanned)?String|CharSequence)\s*(\()?)?([^\r\n]+)")
_RE_GROUP_CONV = re.compile(r"(?:android\.isGroupConversation|isGroupConversation)\s*=\s*true", re.IGNORECASE)
_RE_CONV_TITLE = re.compile(r"android\.conversationTitle=(?:(?:(?:Spannable|Spanned)?String|CharSequence)\s*(\()?)?([^\r\n]+)")
_RE_NOTIF_WHEN = re.compile(r"\bwhen=(\d{10,16})(?:/\d+)?\b")


def _extract_notification_when_s(block: str) -> float | None:
    """Extract Android notification `when` timestamp in epoch seconds."""
    m = _RE_NOTIF_WHEN.search(block)
    if not m:
        return None
    try:
        raw_val = float(m.group(1))
        return raw_val / 1000.0 if raw_val >= 1e12 else raw_val
    except ValueError:
        return None


def _extract_android_field(pattern: re.Pattern[str], block: str) -> str:
    m = pattern.search(block)
    if not m:
        return ""
    has_paren = bool(m.group(1))
    val = m.group(2).strip()
    if has_paren and val.endswith(")"):
        val = val[:-1].strip()
    return val
_RE_SENDER_PREFIX = re.compile(r"^([A-Za-z][A-Za-z0-9 _.-]{1,28}):\s+\S")
_NON_GROUP_PREFIXES: frozenset[str] = frozenset({
    "note", "subject", "re", "fwd", "fw", "otp", "code", "alert", "reminder", "time", "date", "status",
})

_EXTRA_ALLOWED_NOTIF_PKGS: frozenset[str] = frozenset({
    # SMS / RCS
    "com.google.android.apps.messaging",
    "com.android.mms",
    "com.samsung.android.messaging",
    "com.oneplus.mms",
    "com.miui.mms",
    # Dialer / Phone
    "com.google.android.dialer",
    "com.android.dialer",
    "com.samsung.android.dialer",
    "com.android.incallui",
    "com.samsung.android.incallui",
    "com.android.server.telecom",
    # Calendar
    "com.google.android.calendar",
    "com.samsung.android.calendar",
    "com.android.calendar",
})
_RE_MDNS_ENDPOINT = re.compile(r"_adb-tls-connect\._tcp\s+([^\s:]+:\d+)")
_RE_WLAN_IP = re.compile(r"\bsrc\s+(\d{1,3}(?:\.\d{1,3}){3})\b")
_RE_CALL_CATEGORY = re.compile(r"\bcategory=call\b", re.IGNORECASE)
_RE_CALL_STYLE = re.compile(r"Notification\$CallStyle", re.IGNORECASE)
_RE_FULLSCREEN_INTENT = re.compile(r"fullScreenIntent=PendingIntent\{", re.IGNORECASE)
_RE_CALL_TEXT = re.compile(
    r"(?i)\b(?:incoming\s+(?:voice|video|audio)?\s*call|missed\s+(?:voice|video|audio)?\s*call|ongoing\s+(?:voice|video|audio)?\s*call|is\s+calling|calling\.{0,3}|ringing|video\s+call|audio\s+call|voice\s+call)\b"
)


def resolve_adb_binary() -> str | None:
    """Locate `adb` executable from AYU_ADB_PATH, Z:\\platform-tools\\adb.exe, or PATH."""
    env_p = os.environ.get("AYU_ADB_PATH", "").strip()
    if env_p and Path(env_p).is_file():
        return env_p
    win_default = Path(r"Z:\platform-tools\adb.exe")
    if win_default.is_file():
        return str(win_default)
    found = shutil.which("adb")
    return found


_BROWSER_NOISE_PKGS: frozenset[str] = frozenset({
    "com.android.chrome",
    "org.mozilla.firefox",
    "com.brave.browser",
    "com.sec.android.app.sbrowser",
    "com.opera.browser",
    "com.microsoft.emmx",
})

_RE_NON_CHAT_NOISE = re.compile(
    r"(?:close all incognito|incognito tabs?|backup in progress|checking for new messages|"
    r"finished backup|restoring media|download complete|downloading\b)",
    re.IGNORECASE,
)

_RE_CURRENT_FOCUS = re.compile(r"mCurrentFocus=Window\{[^\s]+\s+\w+\s+([a-zA-Z0-9_.]+)/")
_RE_WAKEFULNESS = re.compile(r"mWakefulness=(Awake|Asleep|Dozing|Dreaming)", re.IGNORECASE)
_RE_PHONE_PLATFORMS = re.compile(
    r"\b(web\.whatsapp\.com|whatsapp|instagram\.com|instagram|web\.telegram\.org|telegram|"
    r"discord\.com|discord|slack\.com|slack|mail\.google\.com|gmail)\b",
    re.IGNORECASE,
)
_RE_UI_TEXT_ATTR = re.compile(r'(?:text|content-desc)="([^"]{2,60})"')


def _get_browser_pkgs() -> frozenset[str]:
    try:
        from connections.social_map import get_browser_packages

        return get_browser_packages()
    except Exception:
        return _BROWSER_NOISE_PKGS


def _is_non_chat_noise(pkg: str, title: str, body: str, is_call: bool) -> bool:
    """Filter persistent browser/backup/status notifications that are not human messages."""
    if is_call:
        return False
    combined = f"{title} {body}".strip()
    if not combined:
        return True
    try:
        from connections.social_map import get_non_chat_noise_regex

        noise_rx = get_non_chat_noise_regex()
    except Exception:
        noise_rx = _RE_NON_CHAT_NOISE
    if pkg in _get_browser_pkgs() and noise_rx.search(combined):
        return True
    if noise_rx.search(combined):
        return True
    return False


def is_incoming_call_notification(pkg: str, title: str, body: str, raw_block: str = "") -> bool:
    """
    Detect incoming calls across all Android OEMs (Pixel, Samsung, Xiaomi, OnePlus,
    Oppo, Vivo, AOSP) and all VoIP/messaging apps (WhatsApp, Telegram, Discord, etc.).
    """
    if raw_block and (
        _RE_CALL_CATEGORY.search(raw_block)
        or _RE_CALL_STYLE.search(raw_block)
    ):
        return True
    if raw_block and _RE_FULLSCREEN_INTENT.search(raw_block):
        # fullScreenIntent is also used by alarms (DeskClock) and OEM updaters;
        # only treat it as a call when it comes from a dialer/messaging/VoIP app.
        if pkg in _get_allowed_notif_pkgs() and not re.search(r"\bcategory=(?:alarm|reminder|sys|status)\b", raw_block, re.IGNORECASE):
            return True
    combined = f"{title} {body}".strip()
    if combined and _RE_CALL_TEXT.search(combined) and pkg in _get_allowed_notif_pkgs():
        return True
    return False


def _get_allowed_notif_pkgs() -> frozenset[str]:
    try:
        from connections.social_map import get_messaging_packages

        return get_messaging_packages() | _EXTRA_ALLOWED_NOTIF_PKGS
    except Exception:
        return _EXTRA_ALLOWED_NOTIF_PKGS | frozenset({
            "com.whatsapp",
            "com.whatsapp.w4b",
            "com.instagram.android",
            "org.telegram.messenger",
            "com.discord",
            "com.Slack",
            "com.google.android.gm",
            "com.microsoft.office.outlook",
            "org.thoughtcrime.securesms",
            "com.microsoft.teams",
            "com.facebook.orca",
        })


def is_group_conversation_notification(pkg: str, title: str, body: str, raw_block: str = "") -> bool:
    """Detect Android group conversations from MessagingStyle/conversationTitle/Sender: Message cues."""
    if raw_block:
        if _RE_GROUP_CONV.search(raw_block):
            return True
        conv_t = _extract_android_field(_RE_CONV_TITLE, raw_block).lower()
        if conv_t and conv_t not in ("null", "none"):
            return True
    t_clean = (title or "").strip()
    if re.search(r"\(\d+\s+messages?\)", t_clean, re.IGNORECASE):
        return True
    bm = _RE_SENDER_PREFIX.match((body or "").strip())
    if bm:
        prefix = bm.group(1).strip()
        if prefix.lower() not in _NON_GROUP_PREFIXES and prefix.lower() != t_clean.lower():
            return True
    return False


def parse_dumpsys_notifications_with_when(raw: str) -> dict[str, tuple[str, str, str, bool, bool, float | None]]:
    """
    Parse `adb shell dumpsys notification --noredact` into
    `{key: (pkg, title, text, is_incoming_call, is_group, when_s)}`.
    Drops non-messaging/email/calendar/call packages completely.
    """
    if not raw:
        return {}

    allowed_pkgs = _get_allowed_notif_pkgs()
    results: dict[str, tuple[str, str, str, bool, bool, float | None]] = {}
    matches = list(_RE_NOTIF_RECORD.finditer(raw))
    for i, m in enumerate(matches):
        pkg = m.group(1).strip()
        key = m.group(2).strip()
        if not pkg or not key or pkg in _IGNORED_NOTIF_PKGS:
            continue
        start = m.end()
        end = matches[i + 1].start() if (i + 1) < len(matches) else min(len(raw), start + 2500)
        block = raw[start:end]

        title = _extract_android_field(_RE_TITLE, block)
        body = _extract_android_field(_RE_TEXT, block)
        if not title and not body:
            continue
        if title.lower() in ("null", "none") and body.lower() in ("null", "none"):
            continue
        is_call = is_incoming_call_notification(pkg, title, body, block)
        if not is_call and pkg not in allowed_pkgs:
            continue
        if _is_non_chat_noise(pkg, title, body, is_call):
            continue
        is_group = False if is_call else is_group_conversation_notification(pkg, title, body, block)
        when_s = _extract_notification_when_s(block)
        results[key] = (pkg, title[:180], body[:600], is_call, is_group, when_s)
    return results


def parse_dumpsys_notifications_rich(raw: str) -> dict[str, tuple[str, str, str, bool, bool]]:
    """
    Parse `adb shell dumpsys notification --noredact` into
    `{key: (pkg, title, text, is_incoming_call, is_group)}`.
    Drops non-messaging/email/calendar/call packages completely.
    """
    return {
        k: (pkg, title, body, is_call, is_group)
        for k, (pkg, title, body, is_call, is_group, _when_s) in parse_dumpsys_notifications_with_when(raw).items()
    }


def parse_dumpsys_notifications_detailed(raw: str) -> dict[str, tuple[str, str, str, bool]]:
    """
    Parse `adb shell dumpsys notification --noredact` into
    `{key: (pkg, title, text, is_incoming_call)}`.
    Skips system UI noise, non-messaging packages, and empty notifications.
    """
    return {
        k: (pkg, title, body, is_call)
        for k, (pkg, title, body, is_call, _is_group) in parse_dumpsys_notifications_rich(raw).items()
    }


def parse_dumpsys_notifications(raw: str) -> dict[str, tuple[str, str, str]]:
    """
    Parse `adb shell dumpsys notification --noredact` into `{key: (pkg, title, text)}`.
    Skips system UI noise and empty notifications.
    """
    return {
        k: (pkg, title, body)
        for k, (pkg, title, body, _is_call) in parse_dumpsys_notifications_detailed(raw).items()
    }


def is_bluetooth_device_connected(bt_name: str) -> bool:
    """Best-effort Windows Bluetooth proximity/connected check for a paired device name."""
    target = (bt_name or "").strip()
    if not target or os.name != "nt":
        return False
    try:
        safe = target.replace("'", "''")
        ps_cmd = (
            f"Get-PnpDevice -Class Bluetooth -Status OK -ErrorAction SilentlyContinue | "
            f"Where-Object {{ $_.FriendlyName -like '*{safe}*' }} | Select-Object -First 1 -ExpandProperty FriendlyName"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=4.0,
            shell=False,
        )
        return bool(res.returncode == 0 and res.stdout.strip())
    except Exception:
        return False


class PhoneBridgeHttpIngress:
    """Lightweight local HMAC-SHA256 HTTP server feeding `PhoneBridge.ingest_envelope()`."""

    def __init__(self, phone_bridge: PhoneBridge, host: str = "0.0.0.0", port: int = 18765) -> None:
        self.phone_bridge = phone_bridge
        self.host = host
        self.port = int(port)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._server is not None:
            return
        bridge_ref = self.phone_bridge

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                if self.path.rstrip("/") != "/phone/envelope":
                    self.send_response(404)
                    self.end_headers()
                    return
                try:
                    length = min(65536, max(0, int(self.headers.get("Content-Length", "0"))))
                    raw_body = self.rfile.read(length)
                    payload = json.loads(raw_body.decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise BridgeError("payload must be JSON object")
                    env = bridge_ref.ingest_envelope(payload)
                    resp = json.dumps({"ok": True, "action": env.action_taken}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                except BridgeError as exc:
                    err = json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(err)
                except Exception as exc:
                    err = json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(err)

        self._server = ThreadingHTTPServer((self.host, self.port), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, name="AYU-PhoneHttpIngress", daemon=True)
        self._thread.start()
        logger.info("[PhoneBridgeHTTP] Listening on %s:%d/phone/envelope", self.host, self.port)

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
            self._thread = None


class AdbPhoneDaemon:
    """
    Background proximity auto-connect + notification diff loop for Android ADB.
    Promotes USB/mDNS sessions to `tcpip 5555` so ADB survives Wi-Fi off/on toggles.
    """

    _active_instance: AdbPhoneDaemon | None = None

    @classmethod
    def get_active_instance(cls) -> AdbPhoneDaemon | None:
        """Return the currently running daemon instance, if any."""
        return cls._active_instance

    def __init__(
        self,
        phone_bridge: PhoneBridge,
        *,
        adb_path: str | None = None,
        target: str | None = None,
        bt_name: str | None = None,
        poll_sec: float | None = None,
        auto_tcpip: bool = True,
        bridge_port: int | None = None,
        device_secret: str | None = None,
        on_connect: Callable[[str, str, str], Any] | None = None,
        seen_store_path: str | Path | None = None,
        seen_ttl_s: float = 86400.0,
    ) -> None:
        self.phone_bridge = phone_bridge
        self.adb_path = adb_path or resolve_adb_binary()
        self.target = (target if target is not None else os.environ.get("AYU_PHONE_ADB_TARGET", "")).strip()
        self.bt_name = (bt_name if bt_name is not None else os.environ.get("AYU_PHONE_BT_NAME", "")).strip()
        if poll_sec is None:
            try:
                from core.thresholds import get_threshold

                poll_sec = float(get_threshold("phone_and_ingress", "adb_poll_sec", 1.5))
            except Exception:
                poll_sec = 1.5
        self.poll_sec = max(1.0, float(poll_sec))
        self.auto_tcpip = bool(auto_tcpip)
        self._on_connect = on_connect
        self._last_connect_notify_ts: float = 0.0
        self._last_presence_poll_ts: float = 0.0
        self._last_browser_dump_ts: float = 0.0
        self._cached_browser_hint: str = ""
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_serial: str | None = None
        self._last_disconnect_ts: dict[str, float] = {}
        self._model_cache: dict[str, str] = {}
        self._tcpip_promoted_serials: set[str] = set()
        self._active_notifs: dict[str, tuple[str, str, str]] = {}
        self._seen_store_path: Path | None = Path(seen_store_path) if seen_store_path else None
        self._seen_ttl_s: float = max(60.0, float(seen_ttl_s))
        self._seen_hashes: dict[str, float] = self._load_seen_hashes()
        self._last_bt_check: float = 0.0
        self._http_ingress: PhoneBridgeHttpIngress | None = None

        secret = (device_secret if device_secret is not None else os.environ.get("AYU_PHONE_DEVICE_SECRET", "")).strip()
        if secret and self.phone_bridge.validator is None:
            self.phone_bridge.validator = BridgeValidator({"default": secret.encode("utf-8")})

        port_val = bridge_port if bridge_port is not None else int(os.environ.get("AYU_PHONE_BRIDGE_PORT", "0") or 0)
        if port_val > 0:
            self._http_ingress = PhoneBridgeHttpIngress(self.phone_bridge, port=port_val)

    @property
    def active_serial(self) -> str | None:
        return self._active_serial

    def _run_adb(self, *args: str, timeout: float = 5.0) -> subprocess.CompletedProcess[str] | None:
        if not self.adb_path:
            return None
        try:
            return subprocess.run(
                [self.adb_path, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
            )
        except Exception:
            return None

    def _list_online_devices(self) -> list[str]:
        res = self._run_adb("devices", "-l", timeout=4.0)
        if res is None or res.returncode != 0:
            return []
        serials: list[str] = []
        for line in res.stdout.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2:
                if parts[1] == "device":
                    serials.append(parts[0])
                elif parts[1] == "unauthorized" and not getattr(self, "_warned_unauth", False):
                    self._warned_unauth = True
                    logger.warning(
                        "[AdbPhoneDaemon] Device %s is UNAUTHORIZED — tap 'Always allow from this computer' -> Allow on your phone.",
                        parts[0],
                    )
        return serials

    def _discover_mdns_targets(self) -> list[str]:
        res = self._run_adb("mdns", "services", timeout=3.0)
        if res is None or res.returncode != 0:
            return []
        return _RE_MDNS_ENDPOINT.findall(res.stdout)

    def _try_promote_tcpip(self, serial: str) -> None:
        if not self.auto_tcpip or serial in self._tcpip_promoted_serials:
            return
        # Skip if already connected on persistent :5555
        if serial.endswith(":5555"):
            self._tcpip_promoted_serials.add(serial)
            return
        try:
            if not self.target:
                ip_res = self._run_adb("-s", serial, "shell", "ip", "route", timeout=3.0)
                if ip_res and ip_res.returncode == 0:
                    m = _RE_WLAN_IP.search(ip_res.stdout)
                    if m:
                        self.target = f"{m.group(1)}:5555"
                        logger.info("[AdbPhoneDaemon] Discovered phone LAN target %s", self.target)
            res = self._run_adb("-s", serial, "tcpip", "5555", timeout=5.0)
            if res and res.returncode == 0:
                self._tcpip_promoted_serials.add(serial)
                logger.info("[AdbPhoneDaemon] Promoted %s to persistent tcpip 5555", serial)
        except Exception:
            pass

    def _connect_if_in_range(self) -> str | None:
        devices = self._list_online_devices()
        if devices:
            serial = devices[0]
            self._try_promote_tcpip(serial)
            return serial

        candidates: list[str] = []
        if self.target:
            candidates.append(self.target)
        candidates.extend(t for t in self._discover_mdns_targets() if t not in candidates)

        # Optional BT proximity check triggers immediate connect attempt
        now = time.monotonic()
        if self.bt_name and (now - self._last_bt_check) >= 8.0:
            self._last_bt_check = now
            if is_bluetooth_device_connected(self.bt_name):
                logger.debug("[AdbPhoneDaemon] BT device '%s' in range; probing Wi-Fi ADB...", self.bt_name)

        for ep in candidates:
            res = self._run_adb("connect", ep, timeout=3.5)
            if res and res.returncode == 0 and "connected" in res.stdout.lower():
                devices = self._list_online_devices()
                if devices:
                    self._try_promote_tcpip(devices[0])
                    return devices[0]
        return None

    @staticmethod
    def _notif_hash(pkg: str, title: str, body: str) -> str:
        raw = f"{pkg.strip().lower()}|{title.strip()}|{body.strip()}"
        return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()

    def _load_seen_hashes(self) -> dict[str, float]:
        if self._seen_store_path is None or not self._seen_store_path.is_file():
            return {}
        try:
            data = json.loads(self._seen_store_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {}
            cutoff = time.time() - self._seen_ttl_s
            return {
                str(k): float(v)
                for k, v in data.items()
                if isinstance(v, (int, float)) and float(v) >= cutoff
            }
        except Exception:
            return {}

    def _save_seen_hashes(self) -> None:
        if self._seen_store_path is None:
            return
        try:
            cutoff = time.time() - self._seen_ttl_s
            pruned = {k: v for k, v in self._seen_hashes.items() if v >= cutoff}
            if len(pruned) > 500:
                items = sorted(pruned.items(), key=lambda kv: kv[1], reverse=True)[:500]
                pruned = dict(items)
            self._seen_hashes = pruned
            self._seen_store_path.parent.mkdir(parents=True, exist_ok=True)
            self._seen_store_path.write_text(json.dumps(pruned), encoding="utf-8")
        except Exception:
            pass

    def _poll_phone_presence(self, serial: str) -> None:
        """Lightweight poll of phone screen wakefulness & foreground app package."""
        now_m = time.monotonic()
        if (now_m - self._last_presence_poll_ts) < 3.0:
            return
        self._last_presence_poll_ts = now_m
        try:
            p_res = self._run_adb("-s", serial, "shell", "dumpsys", "power", timeout=2.0)
            screen_on = True
            if p_res and p_res.returncode == 0 and p_res.stdout:
                wm = _RE_WAKEFULNESS.search(p_res.stdout)
                if wm:
                    screen_on = wm.group(1).lower() == "awake"
            fg_pkg = ""
            page_hint = ""
            media_active = False
            if screen_on:
                w_res = self._run_adb("-s", serial, "shell", "dumpsys", "window", "displays", timeout=2.0)
                if w_res and w_res.returncode == 0 and w_res.stdout:
                    fm = _RE_CURRENT_FOCUS.search(w_res.stdout)
                    if fm:
                        fg_pkg = fm.group(1).strip()
                # Mask sensitive apps (banking, password managers, authenticators)
                low_pkg = fg_pkg.lower()
                if any(tok in low_pkg for tok in ("bank", "paytm", "phonepe", "gpay", "upi", "1password", "bitwarden", "keepass", "authenticator")):
                    fg_pkg = "SENSITIVE"
                m_res = self._run_adb("-s", serial, "shell", "dumpsys", "media_session", timeout=2.0)
                if m_res and m_res.returncode == 0 and m_res.stdout:
                    media_active = "state=PlaybackState {state=3" in m_res.stdout or "active=true" in m_res.stdout.lower()
                if fg_pkg in _get_browser_pkgs():
                    try:
                        from core.thresholds import get_threshold

                        dump_int = float(get_threshold("phone_and_ingress", "browser_dump_interval_s", 4.0))
                    except Exception:
                        dump_int = 4.0
                    if (now_m - self._last_browser_dump_ts) >= dump_int:
                        self._last_browser_dump_ts = now_m
                        u_res = self._run_adb("-s", serial, "shell", "uiautomator", "dump", "/dev/tty", timeout=2.5)
                        hint = ""
                        if u_res and u_res.returncode == 0 and u_res.stdout:
                            try:
                                from connections.social_map import get_phone_platform_regex

                                plat_rx = get_phone_platform_regex()
                            except Exception:
                                plat_rx = _RE_PHONE_PLATFORMS
                            pm = plat_rx.search(u_res.stdout)
                            if pm:
                                plat_tok = pm.group(1).lower()
                                snippets: list[str] = []
                                for tm in _RE_UI_TEXT_ATTR.finditer(u_res.stdout):
                                    val = tm.group(1).strip()
                                    if val and val not in snippets:
                                        snippets.append(val)
                                    if len(snippets) >= 6:
                                        break
                                hint = f"{plat_tok} | {' | '.join(snippets)}" if snippets else plat_tok
                        self._cached_browser_hint = hint
                    page_hint = self._cached_browser_hint
                else:
                    self._cached_browser_hint = ""
            self.phone_bridge.update_phone_presence(
                screen_on=screen_on,
                foreground_pkg=fg_pkg,
                page_hint=page_hint,
                media_active=media_active,
            )
        except Exception:
            pass

    def _poll_notifications_once(self, serial: str) -> None:
        res = self._run_adb("-s", serial, "shell", "dumpsys", "notification", "--noredact", timeout=6.0)
        if res is None or res.returncode != 0:
            return
        detailed = parse_dumpsys_notifications_with_when(res.stdout)
        current = {k: (pkg, title, body) for k, (pkg, title, body, _c, _g, _w) in detailed.items()}
        prev = self._active_notifs
        now = time.time()
        cutoff = now - self._seen_ttl_s
        seen_dirty = False

        # New notifications -> POSTED (skip already-seen content hashes across reconnects/restarts)
        for key, (pkg, title, body, is_call, is_group, when_s) in detailed.items():
            if key not in prev:
                call_age_s = max(0.0, now - when_s) if (when_s is not None and 0.0 <= (now - when_s) < 86400.0 * 7) else 0.0
                is_stale_call = bool(is_call and call_age_s >= 120.0)
                chash = self._notif_hash(pkg, title, body)
                effective_cutoff = (now - 45.0) if (is_call and not is_stale_call) else cutoff
                if self._seen_hashes.get(chash, 0.0) >= effective_cutoff:
                    continue
                if not is_call or is_stale_call:
                    self._seen_hashes[chash] = now
                    seen_dirty = True
                else:
                    self._seen_hashes[chash] = now
                notif_meta: dict[str, Any] = {"is_incoming_call": is_call}
                if is_call and when_s is not None:
                    notif_meta["call_age_s"] = round(call_age_s, 1)
                    notif_meta["is_stale_call"] = is_stale_call
                self.phone_bridge.ingest_envelope({
                    "app_pkg": pkg,
                    "sender_title": title,
                    "text_body": body,
                    "thread_key": key,
                    "is_group": is_group,
                    "action_taken": "POSTED",
                    "metadata": notif_meta,
                })

        if seen_dirty:
            self._save_seen_hashes()

        # Disappeared notifications -> MOBILE_DISMISSED
        for key, (pkg, title, _body) in prev.items():
            if key not in current:
                self.phone_bridge.ingest_envelope({
                    "app_pkg": pkg,
                    "sender_title": title,
                    "text_body": "",
                    "thread_key": key,
                    "is_group": False,
                    "action_taken": "MOBILE_DISMISSED",
                })

        self._active_notifs = current

    @staticmethod
    def _device_identity(serial: str) -> str:
        """Normalize Wi-Fi ADB `ip:ephemeral_port` to `ip` so port rotations share identity."""
        s = (serial or "").strip()
        if ":" in s:
            host, _port = s.rsplit(":", 1)
            if host:
                return host
        return s

    def _get_cached_model(self, serial: str) -> str:
        dev_id = self._device_identity(serial)
        cached = self._model_cache.get(dev_id) or self._model_cache.get(serial)
        if cached:
            return cached
        m_res = self._run_adb("-s", serial, "shell", "getprop", "ro.product.model", timeout=2.5)
        model = m_res.stdout.strip() if (m_res and m_res.returncode == 0 and m_res.stdout) else ""
        if model:
            self._model_cache[dev_id] = model
            self._model_cache[serial] = model
        return model

    def _handle_online_serial(self, serial: str, now_m: float | None = None) -> bool:
        """Update active serial and fire `on_connect` only after >=120s true offline hysteresis."""
        curr_m = time.monotonic() if now_m is None else now_m
        prev_serial = self._active_serial
        dev_id = self._device_identity(serial)
        prev_id = self._device_identity(prev_serial) if prev_serial else ""
        was_offline = prev_serial is None
        same_lan_ip = bool(prev_id and prev_id == dev_id)
        if prev_serial != serial:
            logger.info("[AdbPhoneDaemon] Phone bridge ONLINE (%s)", serial)
        self._active_serial = serial
        if not (was_offline and callable(self._on_connect)):
            return False
        if same_lan_ip:
            return False
        last_off = self._last_disconnect_ts.get(dev_id)
        if last_off is not None and (curr_m - last_off) < 120.0:
            return False
        if (curr_m - self._last_connect_notify_ts) < 120.0 and self._last_connect_notify_ts > 0.0:
            return False
        self._last_connect_notify_ts = curr_m
        transport = "Wi-Fi" if ":" in serial else "USB"
        model = self._get_cached_model(serial)
        try:
            self._on_connect(serial, transport, model)
            return True
        except Exception:
            return False

    def _handle_offline(self, now_m: float | None = None) -> None:
        if self._active_serial is not None:
            curr_m = time.monotonic() if now_m is None else now_m
            dev_id = self._device_identity(self._active_serial)
            if dev_id:
                self._last_disconnect_ts[dev_id] = curr_m
            logger.info("[AdbPhoneDaemon] Phone out of range; bridge standby.")
            self._active_serial = None
            self._active_notifs.clear()
            if self.phone_bridge.coverage_monitor is not None:
                self.phone_bridge.coverage_monitor.mark_degraded("android_adb", detail="out_of_range")

    def _run_loop(self) -> None:
        backoff_s = 5.0
        while not self._stop_event.is_set():
            try:
                serial = self._connect_if_in_range()
                if serial:
                    self._handle_online_serial(serial)
                    backoff_s = 5.0
                    if self.phone_bridge.coverage_monitor is not None:
                        self.phone_bridge.coverage_monitor.record_heartbeat("android_adb")
                    self._poll_notifications_once(serial)
                    self._poll_phone_presence(serial)
                    self._stop_event.wait(self.poll_sec)
                else:
                    self._handle_offline()
                    self._stop_event.wait(backoff_s)
                    backoff_s = min(15.0, backoff_s * 1.25)
            except Exception as exc:
                logger.debug("[AdbPhoneDaemon] Loop error: %s", exc)
                self._stop_event.wait(5.0)

    def start(self) -> AdbPhoneDaemon:
        AdbPhoneDaemon._active_instance = self
        if self._http_ingress is not None:
            self._http_ingress.start()
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="AYU-AdbPhoneDaemon", daemon=True)
        self._thread.start()
        logger.info(
            "[AdbPhoneDaemon] Started (adb=%s, target=%s, poll=%.1fs)",
            self.adb_path or "missing",
            self.target or "mdns-auto",
            self.poll_sec,
        )
        return self

    def stop(self) -> None:
        self._stop_event.set()
        if AdbPhoneDaemon._active_instance is self:
            AdbPhoneDaemon._active_instance = None
        if self._http_ingress is not None:
            self._http_ingress.stop()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


__all__ = [
    "AdbPhoneDaemon",
    "PhoneBridgeHttpIngress",
    "is_bluetooth_device_connected",
    "parse_dumpsys_notifications",
    "resolve_adb_binary",
]
