"""
A.Y.U. Cognitive Engine v4.1 — Mobile Notification Companion Bridge & Envelope Validation
═════════════════════════════════════════════════════════════════════════════════════════
Connects Android NotificationListenerService companion envelopes into A.Y.U.:
  - Validates envelopes with HMAC-SHA256, strictly increasing sequence (replay prevention),
    and clock skew window (BridgeValidator [P-36]).
  - Ingests real-time WhatsApp, Telegram, SMS, and Slack mobile notifications.
  - Senses user interactions on phone (MOBILE_REPLIED, MOBILE_DISMISSED).
  - Synchronizes mobile heartbeats with SensorCoverageMonitor.
  - When user replies or dismisses on phone, immediately updates Theory of Mind
    and triggers situation resolution/quieting.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from brain.cognitive.sensory.coverage import SensorCoverageMonitor

logger = logging.getLogger("AYU.Cognitive.Sensory.PhoneBridge")


class BridgeError(ValueError):
    """Raised when a mobile bridge envelope fails validation."""
    pass


class BridgeValidator:
    """
    Defence in depth on top of mTLS + QR-pinned pairing [P-36]:
    Schema/type/length checks, clock-skew window, strictly increasing per-device sequence (replay),
    and HMAC-SHA256 over canonical JSON.
    """
    FIELDS = {
        "app_pkg": str,
        "sender_title": str,
        "text_body": str,
        "thread_key": str,
        "is_group": bool,
        "action_taken": str,
        "ts": (int, float),
        "seq": int,
        "device_id": str,
        "mac": str,
    }
    ACTIONS = {"NONE", "MOBILE_REPLIED", "MOBILE_DISMISSED", "MOBILE_OPENED", "POSTED"}

    def __init__(
        self,
        device_secrets: dict[str, bytes],
        max_skew_s: float = 120.0,
        max_text: int = 4000,
    ):
        self.secrets = device_secrets
        self.skew = max_skew_s
        self.max_text = max_text
        self.last_seq: dict[str, int] = {}

    @staticmethod
    def sign(env: dict[str, Any], secret: bytes) -> str:
        body = json.dumps(
            {k: v for k, v in env.items() if k != "mac"},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hmac.new(secret, body.encode(), hashlib.sha256).hexdigest()

    def validate(self, env: dict[str, Any], now: float) -> dict[str, Any]:
        for k, t in self.FIELDS.items():
            if k not in env or not isinstance(env[k], t) or (t is int and isinstance(env[k], bool)):
                raise BridgeError(f"bad field {k}")
        if env["device_id"] not in self.secrets:
            raise BridgeError("unknown device")
        if len(env["text_body"]) > self.max_text or env["action_taken"] not in self.ACTIONS:
            raise BridgeError("bad payload")
        if not hmac.compare_digest(env["mac"], self.sign(env, self.secrets[env["device_id"]])):
            raise BridgeError("bad mac")
        if abs(now - env["ts"]) > self.skew:
            raise BridgeError("clock skew")
        if env["seq"] <= self.last_seq.get(env["device_id"], -1):
            raise BridgeError("replay")
        self.last_seq[env["device_id"]] = env["seq"]
        return {k: v for k, v in env.items() if k != "mac"}


@dataclass
class MobileNotificationEnvelope:
    app_pkg: str                        # "com.whatsapp", "org.telegram.messenger", "com.google.android.apps.messaging"
    sender_title: str                   # "Rahul", "Dev Team"
    text_body: str                      # "Can you send the contract?"
    thread_key: str                     # "wa_rahul_123"
    is_group: bool = False
    action_taken: str = "POSTED"        # "POSTED" | "MOBILE_REPLIED" | "MOBILE_DISMISSED"
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)


class PhoneBridge:
    """
    Ingests Android companion events and maintains coverage heartbeats.
    """

    APP_PKG_MAP = {
        "com.whatsapp": "whatsapp_mobile",
        "com.whatsapp.w4b": "whatsapp_mobile",
        "org.telegram.messenger": "telegram_mobile",
        "com.google.android.apps.messaging": "sms_mobile",
        "com.Slack": "slack_mobile",
        "com.discord": "discord_mobile",
    }

    def __init__(
        self,
        coverage_monitor: SensorCoverageMonitor | None = None,
        validator: BridgeValidator | None = None,
    ):
        self.coverage_monitor = coverage_monitor
        self.validator = validator
        self._ingress_callbacks: list[Callable[[MobileNotificationEnvelope], None]] = []
        self._action_callbacks: list[Callable[[MobileNotificationEnvelope], None]] = []
        self._phone_screen_on: bool = False
        self._phone_foreground_pkg: str = ""
        self._phone_page_hint: str = ""
        self._phone_presence_ts: float = 0.0
        self._recent_mobile_actions: dict[tuple[str, str], float] = {}

    def register_ingress_callback(self, cb: Callable[[MobileNotificationEnvelope], None]) -> None:
        self._ingress_callbacks.append(cb)

    def register_action_callback(self, cb: Callable[[MobileNotificationEnvelope], None]) -> None:
        self._action_callbacks.append(cb)

    def resolve_channel_id(self, app_pkg: str) -> str:
        """Maps Android package name to standardized channel ID via socialmedia.map."""
        try:
            from connections.social_map import resolve_android_channel

            return resolve_android_channel(app_pkg)
        except Exception:
            return self.APP_PKG_MAP.get(app_pkg.strip(), f"mobile_{app_pkg.split('.')[-1]}")

    @staticmethod
    def normalize_platform_family(raw: str) -> str:
        try:
            from connections.social_map import normalize_platform_family as _map_norm

            return _map_norm(raw)
        except Exception:
            p = (raw or "").lower().strip()
            for tok, fam in (("whatsapp", "whatsapp"), ("instagram", "instagram"), ("insta", "instagram"), ("telegram", "telegram"), ("discord", "discord"), ("slack", "slack"), ("gmail", "email"), ("mail", "email")):
                if tok in p:
                    return fam
            return p

    def update_phone_presence(
        self,
        *,
        screen_on: bool,
        foreground_pkg: str = "",
        page_hint: str = "",
        media_active: bool = False,
        now: float | None = None,
    ) -> None:
        self._phone_screen_on = bool(screen_on)
        self._phone_foreground_pkg = (foreground_pkg or "").strip()
        self._phone_page_hint = (page_hint or "").strip().lower()
        self._phone_media_active = bool(media_active)
        self._phone_presence_ts = float(now if now is not None else time.time())

    def get_phone_presence(self, max_age_s: float = 15.0, now: float | None = None) -> dict[str, Any]:
        curr = float(now if now is not None else time.time())
        fresh = self._phone_presence_ts > 0.0 and (curr - self._phone_presence_ts) <= max_age_s
        if not fresh:
            return {
                "fresh": False,
                "screen_on": False,
                "foreground_pkg": "",
                "platform": "",
                "logged_out": False,
                "media_active": False,
            }
        pkg = self._phone_foreground_pkg
        hint = self._phone_page_hint
        logged_out = ":login_screen" in hint
        hint_base = hint.split(":", 1)[0].split("|", 1)[0].strip()
        if hint_base:
            plat = self.normalize_platform_family(hint_base)
        elif pkg:
            plat = self.normalize_platform_family(self.resolve_channel_id(pkg))
        else:
            plat = ""
        return {
            "fresh": True,
            "screen_on": self._phone_screen_on,
            "foreground_pkg": pkg,
            "platform": plat,
            "page_hint": hint,
            "logged_out": logged_out,
            "media_active": getattr(self, "_phone_media_active", False),
        }

    def was_recently_handled_on_phone(
        self,
        platform: str,
        sender: str,
        *,
        since_ts: float = 0.0,
        window_s: float = 180.0,
        now: float | None = None,
    ) -> bool:
        curr = float(now if now is not None else time.time())
        fam = self.normalize_platform_family(platform)
        s_norm = (sender or "").strip().lower()
        if not s_norm:
            return False
        act_ts = self._recent_mobile_actions.get((fam, s_norm), 0.0)
        if act_ts <= 0.0:
            return False
        return act_ts >= since_ts and (curr - act_ts) <= window_s

    def ingest_envelope(
        self,
        envelope_data: dict[str, Any] | MobileNotificationEnvelope,
        now: float | None = None,
    ) -> MobileNotificationEnvelope:
        """
        Parses raw JSON from Android companion, validates if validator configured,
        records heartbeat, and dispatches callbacks.
        """
        curr = now if now is not None else time.time()
        if isinstance(envelope_data, MobileNotificationEnvelope):
            envelope_dict = {
                "app_pkg": envelope_data.app_pkg,
                "sender_title": envelope_data.sender_title,
                "text_body": envelope_data.text_body,
                "thread_key": envelope_data.thread_key,
                "is_group": envelope_data.is_group,
                "action_taken": envelope_data.action_taken,
                "metadata": envelope_data.metadata,
                "timestamp": envelope_data.timestamp,
            }
        else:
            envelope_dict = dict(envelope_data)

        if self.validator is not None and "mac" in envelope_dict:
            envelope_dict = self.validator.validate(envelope_dict, curr)

        app_pkg = str(envelope_dict.get("app_pkg", "unknown.mobile"))
        channel_id = self.resolve_channel_id(app_pkg)

        # 1. Update heartbeat on coverage monitor
        if self.coverage_monitor:
            is_redacted = bool(envelope_dict.get("is_redacted", False))
            if is_redacted:
                self.coverage_monitor.mark_degraded(channel_id, now=curr, detail="Redacted on lockscreen")
            else:
                self.coverage_monitor.record_heartbeat(channel_id, now=curr)

        # 2. Build structured envelope
        ts_val = envelope_dict.get("timestamp", envelope_dict.get("ts", curr))
        env_ts = float(ts_val) if isinstance(ts_val, (int, float)) else curr
        raw_meta = envelope_dict.get("metadata", {})
        env_meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}

        env = MobileNotificationEnvelope(
            app_pkg=app_pkg,
            sender_title=str(envelope_dict.get("sender_title", "")).strip(),
            text_body=str(envelope_dict.get("text_body", "")).strip(),
            thread_key=str(envelope_dict.get("thread_key", "")).strip(),
            is_group=bool(envelope_dict.get("is_group", False)),
            action_taken=str(envelope_dict.get("action_taken", "POSTED")).upper(),
            timestamp=env_ts,
            metadata=env_meta,
        )

        logger.debug(
            "[PhoneBridge] Received envelope from %s: action=%s, sender='%s'",
            channel_id,
            env.action_taken,
            env.sender_title,
        )

        # 3. Dispatch to appropriate listeners
        if env.action_taken in ("MOBILE_REPLIED", "MOBILE_DISMISSED"):
            fam = self.normalize_platform_family(channel_id)
            s_norm = env.sender_title.strip().lower()
            if s_norm:
                self._recent_mobile_actions[(fam, s_norm)] = curr
                if len(self._recent_mobile_actions) > 128:
                    cutoff = curr - 300.0
                    self._recent_mobile_actions = {
                        k: v for k, v in self._recent_mobile_actions.items() if v >= cutoff
                    }
            for cb in self._action_callbacks:
                try:
                    cb(env)
                except Exception as e:
                    logger.debug("[PhoneBridge] Action callback error: %s", e)
        else:
            for cb in self._ingress_callbacks:
                try:
                    cb(env)
                except Exception as e:
                    logger.debug("[PhoneBridge] Ingress callback error: %s", e)

        return env
