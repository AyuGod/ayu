"""
src/actions/call_assistant.py
═══════════════════════════════════════════════════════════════════════════════
AYU Autonomous Call Attendant & Screening Assistant ("Call Proxy").

Allows AYU to autonomously screen and answer voice/video calls on Windows
(WhatsApp, Microsoft Teams, Windows Phone Link, Zoom, Skype, Google Meet, etc.),
introduce itself as the operator's executive AI assistant, converse with the
caller, transcribe dialogue in real time, gauge urgency, and deliver a structured
executive briefing report.

Includes automated background detection (via Windows Notification Service) that
autonomously picks up and screens incoming calls if the operator does not answer
within a 10-second window.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import sqlite3
import threading
import time
import wave
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import numpy as np
import sounddevice as sd

# Core AYU subsystems
from actions.user import get_user_name
from core.config import AYU_DIR, CALL_REPORTS_DIR as DELIVERABLES_DIR
from speech.gemini import create_gemini_client, get_gemini_api_key

logger = logging.getLogger("AYU.CallAssistant")

# UI Automation hints for Windows call clients and web browsers
_ACCEPT_HINTS = (
    "accept", "answer", "pick up", "join", "join call", "join voice",
    "join the call", "start voice call", "start video call", "join now",
    "ask to join", "start call", "allow", "receive", "admit",
    "start video", "start audio", "call back", "unmute"
)
_DECLINE_HINTS = (
    "decline", "disconnect", "reject", "ignore", "hang up", "end call",
    "leave", "leave call", "leave voice", "leave meeting", "dismiss", "cut", "cancel"
)

_CALL_NOTIFICATION_HINTS = (
    "incoming call",
    "call from",
    "voice call",
    "video call",
    "ringing",
    "calling",
    "incoming video",
    "incoming voice",
    "is calling",
    "join call",
    "join voice",
    "join meeting",
    "wants to call",
    "audio call",
)

_CALL_MODELS: Tuple[str, ...] = (
    "gemini-2.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-flash-latest",
    "gemini-2.0-flash",
    "gemini-2.5-flash",
)


def _ensure_interactive_desktop() -> None:
    """Attaches the calling thread to WinSta0\\default to allow full window inspection and UI automation."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        GENERIC_ALL = 0x10000000
        hwinsta = user32.OpenWindowStationW("WinSta0", False, GENERIC_ALL)
        if hwinsta:
            user32.SetProcessWindowStation(hwinsta)
        hdesk = user32.OpenDesktopW("default", 0, False, GENERIC_ALL)
        if hdesk:
            user32.SetThreadDesktop(hdesk)
    except Exception as exc:
        logger.debug(f"[CallAssistant] Desktop attach notice: {exc}")


def _resolve_app_name(raw_text: str = "", primary_id: str = "", proc_name: str = "") -> str:
    """
    Dynamically identifies the calling app (Discord, WhatsApp, Telegram, Google Meet,
    Instagram Direct, Messenger, Slack, Teams, Zoom, Phone Link, etc.) without rigid
    static dictionary limits.
    """
    text_low = (raw_text or "").lower()
    pid_low = (primary_id or "").lower()
    proc_low = (proc_name or "").lower()

    # 1. Inspect PrimaryId from Windows Push Notification Handler
    if pid_low:
        if "discord" in pid_low:
            return "Discord"
        if "telegram" in pid_low:
            return "Telegram"
        if "whatsapp" in pid_low:
            return "WhatsApp"
        if "yourphone" in pid_low or "phonelink" in pid_low or "phoneexperience" in pid_low:
            return "Phone Link"
        if "teams" in pid_low:
            return "Microsoft Teams"
        if "slack" in pid_low:
            return "Slack"
        if "zoom" in pid_low:
            return "Zoom"
        if "skype" in pid_low:
            return "Skype"

        # Check if notification was posted by a web browser
        browser_match = None
        for b in ("brave", "chrome", "msedge", "edge", "firefox", "opera", "vivaldi"):
            if b in pid_low:
                browser_match = b.capitalize() if b != "msedge" else "Edge"
                break

        if browser_match:
            # Check web social app signatures inside toast payload
            if "whatsapp" in text_low:
                return f"WhatsApp Web ({browser_match})"
            if "telegram" in text_low:
                return f"Telegram Web ({browser_match})"
            if "instagram" in text_low:
                return f"Instagram Direct ({browser_match})"
            if "messenger" in text_low or "facebook" in text_low:
                return f"Messenger ({browser_match})"
            if "meet.google" in text_low or "google meet" in text_low or "meet" in text_low:
                return f"Google Meet ({browser_match})"
            if "discord" in text_low:
                return f"Discord Web ({browser_match})"
            if "zoom" in text_low:
                return f"Zoom Web ({browser_match})"
            if "slack" in text_low:
                return f"Slack Web ({browser_match})"
            if "teams" in text_low:
                return f"Teams Web ({browser_match})"
            return f"Web Call ({browser_match})"

    # 2. Inspect Process Name
    if proc_low:
        if "discord" in proc_low:
            return "Discord"
        if "telegram" in proc_low:
            return "Telegram"
        if "whatsapp" in proc_low:
            return "WhatsApp"
        if "teams" in proc_low:
            return "Microsoft Teams"
        if "slack" in proc_low:
            return "Slack"
        if "zoom" in proc_low:
            return "Zoom"
        if "skype" in proc_low:
            return "Skype"
        if "phoneexperience" in proc_low or "yourphone" in proc_low:
            return "Phone Link"
        for b in ("brave", "chrome", "msedge", "firefox", "opera"):
            if b in proc_low:
                b_name = b.capitalize() if b != "msedge" else "Edge"
                if "whatsapp" in text_low:
                    return f"WhatsApp Web ({b_name})"
                if "telegram" in text_low:
                    return f"Telegram Web ({b_name})"
                if "instagram" in text_low:
                    return f"Instagram Direct ({b_name})"
                if "messenger" in text_low:
                    return f"Messenger ({b_name})"
                if "meet" in text_low:
                    return f"Google Meet ({b_name})"
                return f"Web Call ({b_name})"

    # 3. Inspect Payload / Window Text
    if "whatsapp" in text_low:
        return "WhatsApp"
    if "discord" in text_low:
        return "Discord"
    if "telegram" in text_low:
        return "Telegram"
    if "instagram" in text_low:
        return "Instagram Direct"
    if "messenger" in text_low:
        return "Messenger"
    if "meet.google" in text_low or "google meet" in text_low:
        return "Google Meet"
    if "teams" in text_low:
        return "Microsoft Teams"
    if "zoom" in text_low:
        return "Zoom"
    if "slack" in text_low:
        return "Slack"
    if "skype" in text_low:
        return "Skype"
    if "phone link" in text_low or "phone" in text_low:
        return "Phone Link"

    return "Voice/Video Call"


def _generate_with_fallback(contents: Any, config: Optional[Dict[str, Any]] = None) -> str:
    """Invokes Gemini content generation with multi-tier model fallback."""
    try:
        client = create_gemini_client(timeout_ms=10_000)
    except Exception as exc:
        logger.warning(f"[CallAssistant] Gemini client notice: {exc}")
        return ""

    for model in _CALL_MODELS:
        try:
            kwargs: Dict[str, Any] = {"model": model, "contents": contents}
            if config:
                kwargs["config"] = config
            resp = client.models.generate_content(**kwargs)
            txt = (getattr(resp, "text", "") or "").strip()
            if txt:
                return txt
        except Exception as model_err:
            err_s = str(model_err)
            if "404" in err_s or "NOT_FOUND" in err_s or "429" in err_s:
                continue
            logger.debug(f"[CallAssistant] Model {model} note: {model_err}")
            continue

    return ""


# ---------------------------------------------------------------------------
# Audio Endpoint & Loopback Resolution
# ---------------------------------------------------------------------------

def get_audio_loopback_device() -> Dict[str, Any]:
    """
    Finds the optimal audio input / loopback device to record caller's voice.
    Prioritizes direct hardware loopback (Stereo Mix, VB-Cable) and falls back
    to the system default input endpoint.
    """
    try:
        devices = sd.query_devices()
    except Exception as e:
        logger.warning(f"[CallAssistant] Device query notice: {e}")
        return {"device": None, "channels": 1, "samplerate": 16000, "label": "Default"}

    # 1. Prefer Stereo Mix or Virtual Audio Cable for pristine internal audio
    for i, dev in enumerate(devices):
        if dev.get("max_input_channels", 0) > 0:
            name = (dev.get("name") or "").lower()
            if any(term in name for term in ("stereo mix", "cable output", "vb-audio", "loopback", "what u hear")):
                return {
                    "device": i,
                    "channels": 1,
                    "samplerate": int(dev.get("default_samplerate") or 16000),
                    "label": dev.get("name") or f"Loopback {i}",
                }

    # 2. Fallback to default system input microphone
    try:
        in_dev = sd.default.device[0]
        if in_dev is not None and 0 <= in_dev < len(devices):
            dev = devices[in_dev]
            if dev.get("max_input_channels", 0) > 0:
                return {
                    "device": in_dev,
                    "channels": 1,
                    "samplerate": int(dev.get("default_samplerate") or 16000),
                    "label": dev.get("name") or "Default Mic",
                }
    except Exception:
        pass

    # 3. Any available input endpoint
    for i, dev in enumerate(devices):
        if dev.get("max_input_channels", 0) > 0:
            return {
                "device": i,
                "channels": 1,
                "samplerate": int(dev.get("default_samplerate") or 16000),
                "label": dev.get("name") or f"Input {i}",
            }

    return {"device": None, "channels": 1, "samplerate": 16000, "label": "Fallback"}


def _boost_system_audio_for_call() -> Optional[float]:
    """
    Temporarily raises microphone gain to maximum scalar and un-ducks Python audio
    during the call screening session. Returns original mic level for clean restoration.
    """
    orig_mic_level: Optional[float] = None
    try:
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume, ISimpleAudioVolume
        
        # Un-duck Python process session
        for s in AudioUtilities.GetAllSessions():
            if s.Process and s.Process.name().lower() in ("python.exe", "pythonw.exe"):
                try:
                    vol = s._ctl.QueryInterface(ISimpleAudioVolume)
                    vol.SetMasterVolume(1.0, None)
                    vol.SetMute(0, None)
                except Exception:
                    pass

        # Maximize input microphone capture
        mic_dev = AudioUtilities.GetMicrophone()
        if mic_dev:
            vol_obj = mic_dev.Activate(IAudioEndpointVolume._iid_, 7, None)
            mic_ep = vol_obj.QueryInterface(IAudioEndpointVolume)
            orig_mic_level = mic_ep.GetMasterVolumeLevelScalar()
            mic_ep.SetMasterVolumeLevelScalar(1.0, None)
            mic_ep.SetMute(0, None)
    except Exception as e:
        logger.debug(f"[CallAssistant] Audio boost notice: {e}")

    return orig_mic_level


def _restore_system_audio_after_call(orig_mic_level: Optional[float]) -> None:
    """Restores the operator's microphone level after the call session concludes."""
    if orig_mic_level is not None:
        try:
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            mic_dev = AudioUtilities.GetMicrophone()
            if mic_dev:
                vol_obj = mic_dev.Activate(IAudioEndpointVolume._iid_, 7, None)
                mic_ep = vol_obj.QueryInterface(IAudioEndpointVolume)
                mic_ep.SetMasterVolumeLevelScalar(orig_mic_level, None)
        except Exception as e:
            logger.debug(f"[CallAssistant] Mic restore notice: {e}")


# ---------------------------------------------------------------------------
# Windows Call UI Automation
# ---------------------------------------------------------------------------

def handle_call_action(event: Optional[Dict[str, Any]] = None, action: str = "accept") -> bool:
    """
    Interacts with active Windows call windows, Electron dialogs (Discord), or web browsers
    to accept or decline/hang up an incoming or active voice/video call dynamically.
    """
    _ensure_interactive_desktop()

    action = action.lower().strip()
    is_accept = action in ("accept", "answer", "pick_up", "join")
    hints = _ACCEPT_HINTS if is_accept else _DECLINE_HINTS

    app_hint = ""
    target_hwnd: Optional[int] = None
    if event:
        app_hint = (event.get("app") or event.get("title") or "").lower().strip()
        target_hwnd = event.get("hwnd")

    import ctypes
    import ctypes.wintypes
    import psutil
    user32 = ctypes.windll.user32

    candidate_hwnds: List[Tuple[int, str, str]] = []

    # If exact HWND was tracked during detection, prioritize it
    if target_hwnd and user32.IsWindow(target_hwnd):
        try:
            pid = ctypes.wintypes.DWORD()
            user32.GetWindowThreadProcessId(target_hwnd, ctypes.byref(pid))
            pname = psutil.Process(pid.value).name().lower() if pid.value else ""
            candidate_hwnds.append((target_hwnd, pname, app_hint))
        except Exception:
            candidate_hwnds.append((target_hwnd, "", app_hint))

    # Dynamically scan top-level windows if no target HWND or to find call popups
    if not candidate_hwnds:
        hdesk = user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
        def enum_cb(hwnd, lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            buff = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buff, length + 1)
            title = buff.value.lower()

            pid = ctypes.wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                pname = psutil.Process(pid.value).name().lower()
            except Exception:
                pname = ""

            # Check matching conditions:
            # 1. Target process matches app_hint (e.g. discord.exe, telegram.exe, brave.exe)
            # 2. Window title contains app_hint or call terms
            # 3. Known social / communication / browser process running
            is_match = False
            if app_hint and (app_hint in pname or app_hint in title):
                is_match = True
            elif any(sig in title for sig in ("incoming call", "calling", "ringing", "join call", "join voice", "call from", "meet -")):
                is_match = True
            elif any(c in pname for c in ("discord", "telegram", "whatsapp", "teams", "slack", "zoom", "skype")):
                is_match = True

            if is_match:
                candidate_hwnds.append((hwnd, pname, title))
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
        user32.EnumDesktopWindows(hdesk, WNDENUMPROC(enum_cb), 0)

    # Strategy 1: UIAutomation button click on candidate windows
    try:
        from pywinauto import Application
        for hwnd, pname, wtitle in candidate_hwnds:
            try:
                # Bring window to foreground to trigger Electron / Web accessibility
                SW_RESTORE = 9
                user32.ShowWindow(hwnd, SW_RESTORE)
                user32.SetForegroundWindow(hwnd)
                time.sleep(0.08)

                app = Application(backend="uia").connect(handle=hwnd, timeout=1.0)
                win = app.window(handle=hwnd)

                for ctrl in win.descendants():
                    try:
                        name = (ctrl.window_text() or getattr(getattr(ctrl, "element_info", None), "name", "") or "").lower().strip()
                    except Exception:
                        name = ""

                    if name and any(h == name or f" {h} " in f" {name} " or name.startswith(h) for h in hints):
                        try:
                            ctrl.click_input()
                            logger.info(f"[CallAssistant] UIAutomation triggered '{action}' on '{name}' (HWND: {hwnd}, Proc: {pname})")
                            return True
                        except Exception:
                            pass
            except Exception:
                continue
    except Exception as e:
        logger.debug(f"[CallAssistant] UIAutomation notice: {e}")

    # Strategy 2: Focus and native keyboard shortcuts
    try:
        import pyautogui  # type: ignore[import-untyped]

        # Phone Link specific shortcuts: Win+Alt+A (accept), Win+Alt+D (decline)
        if any("phone" in p or "phone" in t for _, p, t in candidate_hwnds) or "phone" in app_hint:
            if is_accept:
                pyautogui.hotkey("win", "alt", "a")
            else:
                pyautogui.hotkey("win", "alt", "d")
            return True

        # Discord shortcut: If Discord window is focused, Enter accepts incoming call, Esc declines
        if any("discord" in p or "discord" in t for _, p, t in candidate_hwnds) or "discord" in app_hint:
            for hwnd, pname, _ in candidate_hwnds:
                if "discord" in pname:
                    user32.SetForegroundWindow(hwnd)
                    time.sleep(0.05)
                    break
            if is_accept:
                pyautogui.press("enter")
            else:
                pyautogui.press("esc")
            return True

        # Generic web/desktop: Enter for accept, Escape for decline
        if candidate_hwnds:
            user32.SetForegroundWindow(candidate_hwnds[0][0])
            time.sleep(0.05)
        if is_accept:
            pyautogui.press("enter")
        else:
            pyautogui.press("esc")
        return True
    except Exception:
        pass

    return False


# ---------------------------------------------------------------------------
# CallAssistant Core Engine
# ---------------------------------------------------------------------------

class CallAssistant:
    """
    Manages an autonomous call screening session where AYU acts as the operator's proxy.
    """

    _active_instance: Optional["CallAssistant"] = None

    def __init__(
        self,
        event: Optional[Dict[str, Any]] = None,
        app_name: str = "",
        caller_name: str = "",
        ui: Any = None,
        speak_fn: Optional[Callable[[str], None]] = None,
    ):
        self.event = dict(event or {})
        self.ui = ui
        self.speak_fn = speak_fn
        
        # Resolve caller identity and app
        self.caller_name = (
            caller_name
            or self.event.get("title")
            or self.event.get("caller")
            or self.event.get("preview")
            or "Caller"
        ).strip()
        
        self.app_name = (
            app_name
            or self.event.get("app")
            or self.event.get("source")
            or "Phone Call"
        ).strip()
        
        # Grounding: dynamic operator name from AYU user profile / USER.md
        self.operator_name = get_user_name() or "the operator"
        self.start_time = time.time()
        self.is_active = False
        self.transcript: List[Dict[str, str]] = []
        
        self._loop_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._user_took_over = False
        self._orig_mic_level: Optional[float] = None

    @classmethod
    def get_active(cls) -> Optional["CallAssistant"]:
        """Return the current running call assistant instance if any."""
        return cls._active_instance

    def start(self) -> None:
        """Answers the call and launches the AI Call Proxy conversation."""
        CallAssistant._active_instance = self
        self.is_active = True
        self._stop_event.clear()

        # Boost system microphone & un-duck audio
        self._orig_mic_level = _boost_system_audio_for_call()

        logger.info(f"[CallAssistant] Starting call proxy for '{self.caller_name}' on '{self.app_name}'")

        # 1. Answer call via Windows UIAutomation
        try:
            handle_call_action(self.event, "accept")
        except Exception as e:
            logger.warning(f"[CallAssistant] Call answer notice: {e}")

        # 2. Inform UI if connected
        if self.ui and hasattr(self.ui, "write_log"):
            self.ui.write_log(f"📞 CALL SCREENING: Answering call from {self.caller_name} on {self.app_name} as AI Proxy...")

        # 3. Launch the conversational proxy thread
        self._loop_thread = threading.Thread(
            target=self._run_conversation,
            daemon=True,
            name="ayu-call-proxy",
        )
        self._loop_thread.start()

    def take_over(self) -> None:
        """Operator intervenes and takes over the call directly."""
        if not self.is_active:
            return
        
        self._user_took_over = True
        self.is_active = False
        self._stop_event.set()

        # Restore original microphone level immediately
        _restore_system_audio_after_call(self._orig_mic_level)

        handover = f"{self.operator_name} is joining the line right now. Thank you for waiting, please go ahead."
        self._log_turn("AYU", handover)
        self._speak(handover)

        if self.ui and hasattr(self.ui, "write_log"):
            self.ui.write_log(f"SYS: Operator {self.operator_name} took over call with {self.caller_name}.")

        CallAssistant._active_instance = None

    def hang_up(self, message: str = "Thank you for calling. I will relay your message immediately. Have a great day!") -> None:
        """Courteously concludes the call, restores system audio, and renders briefing report."""
        if not self.is_active:
            return
        
        self.is_active = False
        self._stop_event.set()

        if message:
            self._log_turn("AYU", message)
            self._speak(message)
            time.sleep(0.4)

        # Restore original microphone level
        _restore_system_audio_after_call(self._orig_mic_level)

        # Decline / disconnect via Windows action
        try:
            handle_call_action(self.event, "decline")
        except Exception as e:
            logger.warning(f"[CallAssistant] Hang up notice: {e}")

        # Generate post-call briefing report & JSON record
        self._finalize_call_report()
        CallAssistant._active_instance = None

    def _speak(self, text: str) -> None:
        """
        Speaks text to caller synchronously using available voice sink (Gemini Live / SAPI).
        Blocks until utterance completes to avoid acoustic self-listening loops.
        """
        text = (text or "").strip()
        if not text:
            return

        spoken = False

        # 1. Primary: Unified external callback (e.g. Gemini Live voice / Edge TTS)
        if self.speak_fn:
            try:
                import inspect
                sig = inspect.signature(self.speak_fn)
                if "wait_finish" in sig.parameters:
                    self.speak_fn(text, wait_finish=True)  # type: ignore[call-arg]
                else:
                    self.speak_fn(text)
                    time.sleep(max(1.8, len(text.split()) * 0.42))
                spoken = True
            except Exception as e:
                logger.warning(f"[CallAssistant] Primary speech sink notice: {e}")

        # 2. Local Fallback: Windows SAPI (Synchronous, 0ms latency, 100% offline)
        if not spoken:
            try:
                import pythoncom
                import win32com.client
                pythoncom.CoInitialize()
                speaker = win32com.client.Dispatch("SAPI.SpVoice")
                speaker.Volume = 100
                speaker.Speak(text, 0)  # 0 = synchronous
                spoken = True
            except Exception as e:
                logger.warning(f"[CallAssistant] SAPI speech notice: {e}")

    def _log_turn(self, speaker: str, text: str) -> None:
        """Records dialogue turn in chronological session transcript."""
        text = text.strip()
        if not text:
            return
        turn = {
            "speaker": speaker,
            "text": text,
            "time": datetime.now().strftime("%H:%M:%S"),
        }
        self.transcript.append(turn)
        if self.ui and hasattr(self.ui, "write_log"):
            self.ui.write_log(f"[{self.app_name}] {speaker}: {text}")

    def _run_conversation(self) -> None:
        """Main interaction loop. Introduces AYU, gathers caller's purpose, and concludes."""
        time.sleep(0.5)

        # Step 1: Authentic, professional assistant greeting
        greeting = (
            f"Hello! You've reached {self.operator_name}'s assistant. {self.operator_name} is currently occupied, "
            f"but please leave a message and I'll deliver it immediately."
        )
        self._log_turn("AYU", greeting)
        self._speak(greeting)

        audio_spec = get_audio_loopback_device()
        dev_idx = audio_spec.get("device")
        sample_rate = audio_spec.get("samplerate", 16000)
        channels = audio_spec.get("channels", 1)

        turns_count = 0
        max_turns = 2

        while self.is_active and not self._stop_event.is_set() and turns_count < max_turns:
            turns_count += 1

            # Wait for caller speech with fast energy VAD (0.7s silence cut)
            caller_text = self._listen_to_caller(dev_idx, channels, sample_rate, max_wait=8.5)
            if self._stop_event.is_set() or not self.is_active:
                break

            if not caller_text:
                if turns_count == 1:
                    prompt_again = f"I'm listening. Please go ahead with your message for {self.operator_name}."
                    self._log_turn("AYU", prompt_again)
                    self._speak(prompt_again)
                    continue
                else:
                    self.hang_up(f"I couldn't hear anyone on the line. I'll let {self.operator_name} know you called. Goodbye!")
                    break

            self._log_turn("Caller", caller_text)
            clean_caller = caller_text.strip().lower()

            # Caller wants to conclude immediately
            if any(w in clean_caller for w in ("bye", "goodbye", "that's all", "thats all", "thank you bye", "see you")):
                self.hang_up(f"Got it! Thanks for calling, I'll pass that to {self.operator_name} right away. Goodbye!")
                break

            # Urgent / emergency alert
            if any(w in clean_caller for w in ("emergency", "very urgent", "urgent", "need him right now", "call him now", "call immediately")):
                logger.warning(f"[CallAssistant] URGENT CALL DETECTED from {self.caller_name}: {caller_text}")
                if self.ui and hasattr(self.ui, "write_log"):
                    self.ui.write_log(f"🚨 CALL SCREENING URGENT: {self.caller_name} reports an urgent matter!")

            # Brief greeting only without message yet
            words = clean_caller.split()
            is_just_greeting = len(words) <= 3 and any(
                w in clean_caller for w in ("hello", "hi", "hey", "can you hear me", "who is this", "are you there", "hello?")
            )

            if is_just_greeting and turns_count == 1:
                clarification = "Yes, I can hear you clearly. Please go ahead with your message."
                self._log_turn("AYU", clarification)
                self._speak(clarification)
                continue

            # Caller delivered message — synthesize natural closing & disconnect
            closing_reply = self._generate_ai_closing(caller_text)
            self.hang_up(closing_reply)
            break

        if self.is_active:
            self.hang_up()

    def _listen_to_caller(self, dev_idx: Any, channels: int, sample_rate: int, max_wait: float = 8.5) -> str:
        """
        Captures caller utterance with instant low-latency energy Voice Activity Detection (VAD).
        Terminates chunking 0.7s after caller concludes talking.
        """
        recorded_chunks: List[np.ndarray] = []
        speech_detected = False
        silence_after_speech = 0
        start_t = time.time()

        def audio_cb(indata, frames, time_info, status):
            nonlocal speech_detected, silence_after_speech
            lvl = float(np.sqrt(np.mean(np.square(indata, dtype=np.float32))))
            if lvl > 15.0:
                speech_detected = True
                silence_after_speech = 0
                recorded_chunks.append(indata.copy())
            elif speech_detected:
                silence_after_speech += 1
                recorded_chunks.append(indata.copy())

        try:
            with sd.InputStream(
                device=dev_idx,
                channels=channels,
                samplerate=sample_rate,
                dtype="int16",
                blocksize=1600,
                callback=audio_cb,
            ):
                while time.time() - start_t < max_wait:
                    if self._stop_event.is_set() or not self.is_active:
                        return ""
                    if not speech_detected and (time.time() - start_t > 2.6):
                        break
                    if speech_detected and silence_after_speech > 7:
                        break
                    time.sleep(0.04)
        except Exception as exc:
            logger.warning(f"[CallAssistant] Audio capture notice: {exc}")

        if not recorded_chunks:
            return ""

        # Concatenate audio bytes and encode as WAV
        try:
            pcm_data = np.concatenate(recorded_chunks, axis=0).tobytes()
            wav_buf = io.BytesIO()
            with wave.open(wav_buf, "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(pcm_data)
            wav_bytes = wav_buf.getvalue()

            return self._transcribe_audio(wav_bytes)
        except Exception as e:
            logger.warning(f"[CallAssistant] Audio packaging error: {e}")
            return ""

    def _transcribe_audio(self, wav_bytes: bytes) -> str:
        """Sends caller audio snippet to Gemini for low-latency verbatim transcription."""
        try:
            from google.genai import types
            contents = [
                types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                "Transcribe the spoken audio verbatim in English or original language. Return only the transcribed text.",
            ]
            return _generate_with_fallback(contents)
        except Exception as e:
            logger.warning(f"[CallAssistant] Audio transcription error: {e}")
            return ""

    def _generate_ai_closing(self, caller_text: str) -> str:
        """Generates a warm, natural 1-sentence closing acknowledgment."""
        prompt = f"""You are answering a live phone call on behalf of {self.operator_name}.
The caller just said: "{caller_text}".

Your goal:
Acknowledge receipt of their message in ONE short, natural, warm sentence, confirm you will pass it to {self.operator_name} right away, and say goodbye.
Rules:
- Professional yet friendly assistant tone.
- Maximum 14 words.
- Output ONLY the exact spoken response line, nothing else. No markdown, no quotes.
"""
        txt = _generate_with_fallback(prompt)
        if txt:
            return txt.strip('"')

        return f"Got it! I've noted that down and I will relay it to {self.operator_name} right away. Goodbye!"

    def _finalize_call_report(self) -> Dict[str, Any]:
        """Generates structured JSON report and human-readable Markdown briefing deliverable."""
        duration_sec = int(time.time() - self.start_time)
        mins, secs = divmod(duration_sec, 60)
        duration_str = f"{mins}m {secs}s" if mins > 0 else f"{secs}s"

        history_text = "\n".join(f"[{t['time']}] {t['speaker']}: {t['text']}" for t in self.transcript)
        
        summary = "Caller called but left no detailed message."
        action_item = f"Notify {self.operator_name} of missed call."
        urgency = "Normal"

        if self.transcript:
            sum_prompt = f"""Summarize this screened phone call for {self.operator_name}:
Caller: {self.caller_name}
Application: {self.app_name}
Duration: {duration_str}

Transcript:
{history_text}

Output a clean JSON object:
{{
  "summary": "1-2 sentence executive summary of caller message",
  "urgency": "Low|Normal|High|Emergency",
  "action_item": "Clear next action for {self.operator_name}"
}}
"""
            raw_json = _generate_with_fallback(
                sum_prompt,
                config={"response_mime_type": "application/json"},
            )
            if raw_json:
                try:
                    data = json.loads(raw_json)
                    summary = data.get("summary", summary)
                    urgency = data.get("urgency", urgency)
                    action_item = data.get("action_item", action_item)
                except Exception as e:
                    logger.warning(f"[CallAssistant] Summary parse notice: {e}")

        DELIVERABLES_DIR.mkdir(parents=True, exist_ok=True)
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        report_data = {
            "caller": self.caller_name,
            "app": self.app_name,
            "operator": self.operator_name,
            "duration": duration_str,
            "timestamp": datetime.now().isoformat(),
            "summary": summary,
            "urgency": urgency,
            "action_item": action_item,
            "transcript": self.transcript,
        }

        # 1. Save Structured JSON Record
        json_path = DELIVERABLES_DIR / f"call_report_{timestamp_str}.json"
        try:
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(report_data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.warning(f"[CallAssistant] JSON write error: {e}")

        # 2. Save Clean Executive Markdown Card
        md_path = DELIVERABLES_DIR / f"call_report_{timestamp_str}.md"
        try:
            md_content = f"""# 📞 Call Briefing: {self.caller_name}

- **Application**: {self.app_name}
- **Operator**: {self.operator_name}
- **Duration**: {duration_str}
- **Urgency**: **{urgency.upper()}**
- **Date**: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

---

## 📋 Executive Summary
{summary}

## ⚡ Action Item
> **{action_item}**

## 💬 Dialogue Transcript
"""
            for turn in self.transcript:
                md_content += f"- **[{turn['time']}] {turn['speaker']}**: {turn['text']}\n"

            with open(md_path, "w", encoding="utf-8") as f:
                f.write(md_content)
            report_data["markdown_report"] = str(md_path)
        except Exception as e:
            logger.warning(f"[CallAssistant] Markdown write error: {e}")

        # Post-screening notification log
        report_log = (
            f"📞 CALL SCREENED: {self.caller_name} ({self.app_name})\n"
            f"• Summary: {summary}\n"
            f"• Action: {action_item} [Urgency: {urgency}]\n"
            f"• Duration: {duration_str}"
        )
        if self.ui and hasattr(self.ui, "write_log"):
            self.ui.write_log(report_log)

        # Spoken debriefing to the operator
        spoken_debrief = f"{self.operator_name}, I screened the call from {self.caller_name} on {self.app_name}. {summary}"
        self._speak(spoken_debrief)

        return report_data


# ---------------------------------------------------------------------------
# Autonomous Call Detection & 10-Second Auto-Pickup Watcher
# ---------------------------------------------------------------------------

class CallWatcher:
    """
    Background listener that continuously monitors Windows Notifications (wpndatabase.db)
    and active windows for incoming calls. If an incoming call is not answered by the
    operator within `auto_pickup_seconds` (default: 10s), AYU automatically picks up
    the call as an AI proxy.
    """

    _instance: Optional["CallWatcher"] = None

    def __init__(
        self,
        auto_pickup_seconds: float = 10.0,
        ui: Any = None,
        speak_fn: Optional[Callable[[str], None]] = None,
    ):
        self.auto_pickup_seconds = max(3.0, float(auto_pickup_seconds))
        self.ui = ui
        self.speak_fn = speak_fn
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._seen_notification_ids: Set[int] = set()
        self._active_call_timer: Optional[threading.Timer] = None
        self._pending_call: Optional[Dict[str, Any]] = None
        self._lock = threading.Lock()

        # Resolve Windows Push Notification database
        local = os.environ.get("LOCALAPPDATA", "")
        self._wpn_db = Path(local) / "Microsoft" / "Windows" / "Notifications" / "wpndatabase.db"

    @classmethod
    def get_instance(cls) -> Optional["CallWatcher"]:
        return cls._instance

    def start(self) -> None:
        """Starts background monitoring."""
        with self._lock:
            if self._running:
                return
            CallWatcher._instance = self
            self._running = True
            self._stop_event.clear()
            
            # Prime seen IDs with current max
            self._prime_max_notification_id()
            
            self._thread = threading.Thread(
                target=self._monitor_loop,
                daemon=True,
                name="ayu-call-watcher",
            )
            self._thread.start()
            logger.info(f"[CallWatcher] Online (Auto-pickup threshold: {self.auto_pickup_seconds}s)")

    def stop(self) -> None:
        """Stops background monitoring and clears pending countdowns."""
        with self._lock:
            self._running = False
            self._stop_event.set()
            if self._active_call_timer:
                try:
                    self._active_call_timer.cancel()
                except Exception:
                    pass
                self._active_call_timer = None
            self._pending_call = None
            CallWatcher._instance = None
            logger.info("[CallWatcher] Stopped.")

    def _prime_max_notification_id(self) -> None:
        """Primes current max toast ID so past notifications are not re-triggered."""
        if not self._wpn_db.exists():
            return
        try:
            with sqlite3.connect(f"file:{self._wpn_db}?mode=ro", uri=True, timeout=1.5) as con:
                cur = con.cursor()
                cur.execute("SELECT COALESCE(MAX(Id), 0) FROM Notification WHERE Type='toast'")
                row = cur.fetchone()
                if row and row[0]:
                    max_id = int(row[0])
                    # Populate recent IDs window
                    self._seen_notification_ids = set(range(max(0, max_id - 50), max_id + 1))
        except Exception as e:
            logger.debug(f"[CallWatcher] Prime notice: {e}")

    def _monitor_loop(self) -> None:
        """Continuous polling loop scanning for new incoming calls via toasts and active windows."""
        _ensure_interactive_desktop()
        while self._running and not self._stop_event.is_set():
            try:
                self._poll_wpn_database()
            except Exception as exc:
                logger.debug(f"[CallWatcher] WPN polling notice: {exc}")

            try:
                self._poll_active_call_windows()
            except Exception as exc:
                logger.debug(f"[CallWatcher] Window polling notice: {exc}")

            time.sleep(0.8)

    def _poll_wpn_database(self) -> None:
        """Queries WPN database for fresh incoming call toasts, joined with NotificationHandler."""
        if not self._wpn_db.exists():
            return

        try:
            with sqlite3.connect(f"file:{self._wpn_db}?mode=ro", uri=True, timeout=1.0) as con:
                cur = con.cursor()
                cur.execute(
                    """
                    SELECT n.Id, n.Payload, n.ArrivalTime, COALESCE(h.PrimaryId, '')
                    FROM Notification n
                    LEFT JOIN NotificationHandler h ON n.HandlerId = h.RecordId
                    WHERE n.Type='toast' 
                    ORDER BY n.Id DESC 
                    LIMIT 8
                    """
                )
                rows = cur.fetchall()
        except Exception:
            return

        for row in rows:
            nid = int(row[0])
            if nid in self._seen_notification_ids:
                continue
            self._seen_notification_ids.add(nid)
            # Prune memory if cache grows large
            if len(self._seen_notification_ids) > 400:
                self._seen_notification_ids = set(list(self._seen_notification_ids)[-200:])

            payload = row[1]
            primary_id = str(row[3]) if len(row) > 3 and row[3] else ""
            if isinstance(payload, bytes):
                raw = payload.decode("utf-8", "ignore")
            else:
                raw = str(payload or "")

            call_info = self._parse_call_payload(raw, primary_id=primary_id)
            if call_info:
                call_info["notification_id"] = nid
                self._on_incoming_call_detected(call_info)
                break

    def _poll_active_call_windows(self) -> None:
        """
        Actively scans interactive desktop windows for Discord, Telegram, WhatsApp,
        Google Meet, and web browser calling dialogs that may ring without posting
        a Windows toast notification.
        """
        import ctypes
        import ctypes.wintypes
        import psutil

        user32 = ctypes.windll.user32
        hdesk = user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
        if not hdesk:
            return

        active = CallAssistant.get_active()
        if active is not None and active.is_active:
            return

        CALL_SIGS = (
            "incoming call",
            "calling...",
            "is calling",
            "ringing",
            "join call",
            "join voice",
            "incoming voice",
            "incoming video",
            "call from",
        )

        detected: Optional[Dict[str, Any]] = None
        discord_candidates: List[Tuple[int, str, str]] = []

        def _make_detected(
            hwnd: int,
            title: str,
            pname: str,
            discord_matched_caller: Optional[str] = None,
        ) -> Optional[Dict[str, Any]]:
            call_key = f"{hwnd}_{title}"
            seen = getattr(self, "_seen_window_call_keys", None)
            if seen is None:
                seen = set()
                setattr(self, "_seen_window_call_keys", seen)
            if call_key in seen:
                return None
            seen.add(call_key)
            if len(seen) > 200:
                setattr(self, "_seen_window_call_keys", set(list(seen)[-100:]))

            app_name = "Discord" if discord_matched_caller else _resolve_app_name(raw_text=title, proc_name=pname)

            caller = discord_matched_caller or "Incoming Caller"
            if not discord_matched_caller:
                cleaned = title
                for rem in ("Incoming voice call from", "Incoming video call from", "Incoming call from", "Incoming call", "Call from", "is calling"):
                    cleaned = cleaned.replace(rem, "").strip()
                for app_suffix in ("- Discord", "- Brave", "- Google Chrome", "- Microsoft Edge", "- WhatsApp"):
                    cleaned = cleaned.replace(app_suffix, "").strip()
                if cleaned and len(cleaned.split()) <= 4:
                    caller = cleaned

            return {
                "app": app_name,
                "caller": caller,
                "hwnd": hwnd,
                "process": pname,
                "title": title,
                "source": "window_watch",
                "detected_time": time.time(),
            }

        def enum_cb(hwnd, lparam):
            nonlocal detected
            if detected:
                return True
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buff = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buff, length + 1)
            title = buff.value.strip()
            title_low = title.lower()

            pid = ctypes.wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                pname = psutil.Process(pid.value).name().lower()
            except Exception:
                pname = ""

            # 1. Direct window title signature
            has_call_sig = any(sig in title_low for sig in CALL_SIGS)

            # 2. Browser tab titles like: "(1) 📞 WhatsApp", "(1) Incoming call", "Meet - "
            if not has_call_sig and any(b in pname for b in ("brave", "chrome", "msedge", "firefox")):
                if "📞" in title or ("incoming" in title_low and "call" in title_low) or "meet.google" in title_low:
                    has_call_sig = True

            if has_call_sig:
                detected = _make_detected(hwnd, title, pname)
                return True

            # 3. Defer Discord UIA inspection until after EnumDesktopWindows returns
            # (never import pywinauto or initialize COM inside a Win32 enum callback).
            if "discord" in pname and (title.startswith("@") or "discord" in title_low):
                discord_candidates.append((int(hwnd), title, pname))
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
        user32.EnumDesktopWindows(hdesk, WNDENUMPROC(enum_cb), 0)

        if not detected and discord_candidates:
            from core.com_guard import com_initialized
            with com_initialized():
                try:
                    from pywinauto import Application
                    for hwnd, title, pname in discord_candidates:
                        raw_c = title.split("-")[0].replace("@", "").strip() if title.startswith("@") else "Discord Caller"
                        try:
                            d_app = Application(backend="uia").connect(handle=hwnd, timeout=0.3)
                            d_win = d_app.window(handle=hwnd)
                            call_btn = d_win.child_window(
                                title_re=".*(In a call|Join the call|Join Call|Join Voice|Start Voice Call|is calling).*",
                                control_type="Button",
                            )
                            if call_btn.exists(timeout=0.15):
                                detected = _make_detected(hwnd, title, pname, discord_matched_caller=raw_c)
                                if detected:
                                    break
                        except Exception:
                            continue
                except Exception:
                    pass

        if detected:
            self._on_incoming_call_detected(detected)

    def _parse_call_payload(self, raw_xml: str, primary_id: str = "") -> Optional[Dict[str, Any]]:
        """Parses toast XML payload to detect if it is an incoming voice/video call."""
        if not raw_xml:
            return None

        texts: List[str] = []
        actions: List[str] = []

        try:
            root = ET.fromstring(raw_xml)
            for node in root.findall(".//text"):
                t = (node.text or "").strip()
                if t:
                    texts.append(t)
            for node in root.findall(".//action"):
                c = (node.get("content") or "").strip()
                if c:
                    actions.append(c)
        except Exception:
            return None

        combined = " ".join(texts + actions + [raw_xml]).lower()

        # Check if payload contains call hints
        is_call = any(hint in combined for hint in _CALL_NOTIFICATION_HINTS)
        if not is_call and ("call" in combined and any(a in combined for a in ("accept", "answer", "decline", "reject"))):
            is_call = True

        if not is_call:
            return None

        # Resolve app dynamically
        detected_app = _resolve_app_name(raw_text=combined, primary_id=primary_id)

        # Resolve caller
        caller = "Incoming Caller"
        for t in texts:
            t_low = t.lower()
            if any(w in t_low for w in ("call from", "incoming", "is calling")):
                cleaned = t
                for rem in (
                    "Incoming voice call from",
                    "Incoming video call from",
                    "Incoming call from",
                    "Incoming Call",
                    "incoming call",
                    "Call from",
                    "is calling you",
                    "is calling",
                ):
                    cleaned = cleaned.replace(rem, "").strip()
                if cleaned and cleaned.lower() not in ("incoming call", "voice call", "video call", "call", "incoming"):
                    caller = cleaned
                    break
            elif len(t.split()) <= 4 and not any(w in t_low for w in ("whatsapp", "teams", "calling", "ringing", "discord", "chrome", "brave", "incoming call", "voice call", "video call")):
                caller = t

        return {
            "app": detected_app,
            "caller": caller,
            "raw": raw_xml,
            "primary_id": primary_id,
            "texts": texts,
            "actions": actions,
            "detected_time": time.time(),
        }

    def _on_incoming_call_detected(self, call_info: Dict[str, Any]) -> None:
        """Fired when a new ringing call arrives. Starts 10-second auto-pickup countdown."""
        active = CallAssistant.get_active()
        if active is not None and active.is_active:
            return

        with self._lock:
            # Cancel previous pending timer if any
            if self._active_call_timer:
                try:
                    self._active_call_timer.cancel()
                except Exception:
                    pass

            self._pending_call = call_info
            caller = call_info.get("caller", "Caller")
            app = call_info.get("app", "Phone")

            logger.info(
                f"[CallWatcher] Incoming call from '{caller}' on '{app}'. "
                f"Operator has {self.auto_pickup_seconds}s to answer before AYU auto-picks up."
            )

            if self.ui and hasattr(self.ui, "write_log"):
                self.ui.write_log(
                    f"🔔 INCOMING CALL: {caller} on {app}. Autopicking in {int(self.auto_pickup_seconds)}s if unanswered..."
                )

            # Start the 10-second countdown timer
            self._active_call_timer = threading.Timer(
                self.auto_pickup_seconds,
                self._execute_auto_pickup,
                args=[call_info],
            )
            self._active_call_timer.daemon = True
            self._active_call_timer.start()

    def _execute_auto_pickup(self, call_info: Dict[str, Any]) -> None:
        """Triggered when the 10-second timer expires and operator has not answered."""
        with self._lock:
            if not self._running:
                return

            # Check if an instance is already active
            active = CallAssistant.get_active()
            if active is not None and active.is_active:
                self._pending_call = None
                return

            caller = call_info.get("caller", "Caller")
            app = call_info.get("app", "Phone")

            logger.info(f"[CallWatcher] 10s timeout expired. AYU autonomously screening call from '{caller}' on '{app}'...")
            
            if self.ui and hasattr(self.ui, "write_log"):
                self.ui.write_log(f"🤖 AUTO-PICKUP: Operator did not answer within {int(self.auto_pickup_seconds)}s. AYU screening call...")

            # Launch call proxy assistant
            start_call_proxy(
                event=call_info,
                app_name=app,
                caller_name=caller,
                ui=self.ui,
                speak_fn=self.speak_fn,
            )
            self._pending_call = None


# ---------------------------------------------------------------------------
# Public Helper Entrypoints
# ---------------------------------------------------------------------------

def start_call_proxy(
    event: Optional[Dict[str, Any]] = None,
    app_name: str = "",
    caller_name: str = "",
    ui: Any = None,
    speak_fn: Optional[Callable[[str], None]] = None,
) -> CallAssistant:
    """Helper entry point to initialize and start the autonomous call proxy assistant."""
    assistant = CallAssistant(
        event=event,
        app_name=app_name,
        caller_name=caller_name,
        ui=ui,
        speak_fn=speak_fn,
    )
    assistant.start()
    return assistant


def take_over_active_call() -> bool:
    """Invoked when operator commands AYU to take over the active call."""
    inst = CallAssistant.get_active()
    if inst and inst.is_active:
        inst.take_over()
        return True
    return False


def hang_up_active_call(message: Optional[str] = None) -> bool:
    """Invoked when operator commands AYU to end the screened call."""
    inst = CallAssistant.get_active()
    if inst and inst.is_active:
        if message:
            inst.hang_up(message=message)
        else:
            inst.hang_up()
        return True
    return False


def get_active_call_assistant() -> Optional[CallAssistant]:
    """Retrieve the active CallAssistant instance if running."""
    return CallAssistant.get_active()


def start_call_watcher(
    auto_pickup_seconds: float = 10.0,
    ui: Any = None,
    speak_fn: Optional[Callable[[str], None]] = None,
) -> CallWatcher:
    """
    Starts background incoming call listener. Autonomously picks up and screens
    the call if operator does not answer within `auto_pickup_seconds` (default: 10s).
    Idempotent: if already running, reuses the active instance.
    """
    watcher = CallWatcher.get_instance()
    if watcher is not None and watcher._running:
        if ui is not None:
            watcher.ui = ui
        if speak_fn is not None:
            watcher.speak_fn = speak_fn
        return watcher

    watcher = CallWatcher(auto_pickup_seconds=auto_pickup_seconds, ui=ui, speak_fn=speak_fn)
    watcher.start()
    return watcher


def stop_call_watcher() -> None:
    """Stops the background incoming call listener."""
    watcher = CallWatcher.get_instance()
    if watcher:
        watcher.stop()


def is_call_watcher_active() -> bool:
    """Returns True if background call watcher is currently online."""
    watcher = CallWatcher.get_instance()
    return bool(watcher and watcher._running)


def find_active_or_incoming_call(app_filter: str = "") -> Optional[Dict[str, Any]]:
    """
    Actively inspects the Windows system (pending timers, wpndatabase toasts,
    and live desktop windows across Discord, WhatsApp, Google Meet, Teams, etc.)
    for any currently ringing or incoming voice/video call.
    """
    _ensure_interactive_desktop()
    app_filt = (app_filter or "").lower().strip()

    # 1. Check if CallWatcher already has an active countdown timer
    watcher = CallWatcher.get_instance()
    if watcher and watcher._pending_call:
        pend = watcher._pending_call
        if not app_filt or app_filt in (pend.get("app") or "").lower():
            return pend

    # 2. Check wpndatabase.db for fresh ringing toasts
    local = os.environ.get("LOCALAPPDATA", "")
    wpn_db = Path(local) / "Microsoft" / "Windows" / "Notifications" / "wpndatabase.db"
    if wpn_db.exists():
        try:
            with sqlite3.connect(f"file:{wpn_db}?mode=ro", uri=True, timeout=1.0) as con:
                cur = con.cursor()
                cur.execute(
                    """
                    SELECT n.Id, n.Payload, n.ArrivalTime, COALESCE(h.PrimaryId, '')
                    FROM Notification n
                    LEFT JOIN NotificationHandler h ON n.HandlerId = h.RecordId
                    WHERE n.Type='toast' 
                    ORDER BY n.Id DESC 
                    LIMIT 4
                    """
                )
                rows = cur.fetchall()
                if watcher:
                    for row in rows:
                        nid = int(row[0])
                        payload = row[1]
                        prim_id = str(row[3]) if len(row) > 3 and row[3] else ""
                        raw = payload.decode("utf-8", "ignore") if isinstance(payload, bytes) else str(payload or "")
                        cinfo = watcher._parse_call_payload(raw, primary_id=prim_id)
                        if cinfo:
                            if not app_filt or app_filt in (cinfo.get("app") or "").lower():
                                cinfo["notification_id"] = nid
                                return cinfo
        except Exception as e:
            logger.debug(f"[CallAssistant] WPN scan notice: {e}")

    # 3. Check live desktop windows (Discord, browsers, VoIP clients)
    import ctypes
    import ctypes.wintypes
    import psutil
    user32 = ctypes.windll.user32
    hdesk = user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
    if not hdesk:
        return None

    detected: Optional[Dict[str, Any]] = None

    def enum_scan_cb(hwnd, lparam):
        nonlocal detected
        if detected:
            return True
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buff, length + 1)
        title = buff.value.strip()
        title_low = title.lower()

        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            pname = psutil.Process(pid.value).name().lower()
        except Exception:
            pname = ""

        # Discord check
        if "discord" in pname:
            if not app_filt or "discord" in app_filt:
                raw_c = title.split("-")[0].replace("@", "").strip() if title.startswith("@") else "Discord Caller"
                try:
                    from pywinauto import Application
                    d_app = Application(backend="uia").connect(handle=hwnd, timeout=0.3)
                    d_win = d_app.window(handle=hwnd)
                    call_btn = d_win.child_window(
                        title_re=".*(In a call|Join the call|Join Call|Join Voice|Start Voice Call|is calling).*",
                        control_type="Button",
                    )
                    if call_btn.exists(timeout=0.15):
                        detected = {
                            "app": "Discord",
                            "caller": raw_c,
                            "hwnd": hwnd,
                            "process": pname,
                            "title": title,
                            "matched_button": call_btn.window_text(),
                            "source": "discord_live",
                            "detected_time": time.time(),
                        }
                        return True
                except Exception:
                    pass

        # Browser check (Meet, WhatsApp Web, Telegram Web)
        if any(b in pname for b in ("brave", "chrome", "msedge", "firefox")):
            if not app_filt or any(b in app_filt for b in ("browser", "web", "meet", "whatsapp", "telegram")):
                if "📞" in title or ("incoming" in title_low and "call" in title_low) or "meet.google" in title_low:
                    app_name = _resolve_app_name(raw_text=title, proc_name=pname)
                    caller = "Incoming Caller"
                    cleaned = title
                    for rem in ("Incoming voice call from", "Incoming video call from", "Incoming call from", "Incoming call", "Call from", "is calling"):
                        cleaned = cleaned.replace(rem, "").strip()
                    for app_suffix in ("- Brave", "- Google Chrome", "- Microsoft Edge", "- WhatsApp"):
                        cleaned = cleaned.replace(app_suffix, "").strip()
                    if cleaned and len(cleaned.split()) <= 4:
                        caller = cleaned
                    detected = {
                        "app": app_name,
                        "caller": caller,
                        "hwnd": hwnd,
                        "process": pname,
                        "title": title,
                        "source": "browser_live",
                        "detected_time": time.time(),
                    }
                    return True

        # General VoIP app window signature
        if any(sig in title_low for sig in ("incoming call", "calling...", "is calling", "ringing", "join call")):
            if not app_filt or app_filt in pname or app_filt in title_low:
                app_name = _resolve_app_name(raw_text=title, proc_name=pname)
                caller = "Incoming Caller"
                cleaned = title
                for rem in ("Incoming voice call from", "Incoming video call from", "Incoming call from", "Incoming call", "Call from", "is calling"):
                    cleaned = cleaned.replace(rem, "").strip()
                if cleaned and len(cleaned.split()) <= 4:
                    caller = cleaned
                detected = {
                    "app": app_name,
                    "caller": caller,
                    "hwnd": hwnd,
                    "process": pname,
                    "title": title,
                    "source": "window_live",
                    "detected_time": time.time(),
                }
                return True

        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    user32.EnumDesktopWindows(hdesk, WNDENUMPROC(enum_scan_cb), 0)

    return detected
