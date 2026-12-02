"""
connections/instagram/service.py
═══════════════════════════════════════════════════════════════════════════════
Core Instagram Service integrating the persistent browser worker,
Instagrapi REST client fallback, story sentry, and background DM daemon.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, TYPE_CHECKING

if TYPE_CHECKING:
    from instagrapi import Client
    INSTAGRAPI_AVAILABLE: bool = True
else:
    try:
        from instagrapi import Client
        INSTAGRAPI_AVAILABLE = True
    except ImportError:
        Client = Any
        INSTAGRAPI_AVAILABLE = False

from .auth.login import (
    _auth_lock,
    _login_active,
    _login_completed_event,
    launch_browser_login,
)
from .browser.worker import BrowserInstagramWorker
from .config import (
    BROWSER_PROFILE_DIR,
    SESSION_PATH,
    _load_seen_stories,
    _load_watched_story_users,
    _resolve_instagram_alias,
    _save_seen_stories,
    _save_watched_story_users,
    ig_log,
    load_unified_config,
    save_unified_config,
)
from .database import (
    get_all_threads,
    get_insta_db,
    get_known_insta_message_hashes,
    get_thread_by_id,
    get_thread_by_user,
    get_thread_watermark,
    normalize_msg_keys,
    record_insta_message,
    record_insta_profile,
    record_insta_story,
    record_messages_batch,
    record_thread,
    set_thread_watermark,
)
from .exceptions import InstagramSessionExpired
from .utils import kill_browser_processes, speak_native


def _extract_message_text(msg: Any) -> str:
    """
    Extracts descriptive text from an Instagram message object (Instagrapi).
    Accurately titles Reels, Posts, Stories, and Voice messages with creator and link,
    instead of falling back to generic 'attachment'.
    """
    raw_text = getattr(msg, "text", "") or ""
    if raw_text and str(raw_text).strip():
        return str(raw_text).strip()

    item_type = str(getattr(msg, "item_type", "") or "").lower()
    xma = getattr(msg, "xma_share", None)
    clip = getattr(msg, "clip", None)
    media_share = getattr(msg, "media_share", None)

    # 1. Instagram Reel (clip / xma_clip)
    if "clip" in item_type or clip or (
        xma and "reel" in str(getattr(xma, "video_url", "")).lower()
    ):
        creator = ""
        reel_url = ""
        if xma:
            creator = str(getattr(xma, "header_title_text", "") or "").strip()
            raw_url = str(getattr(xma, "video_url", "") or "")
            reel_url = raw_url.split("?")[0] if raw_url else ""
        elif clip:
            clip_user = getattr(clip, "user", None)
            creator = str(getattr(clip_user, "username", "") or "").strip()
            clip_code = str(getattr(clip, "code", "") or "").strip()
            reel_url = (
                f"https://www.instagram.com/reel/{clip_code}/"
                if clip_code
                else ""
            )

        if creator and reel_url:
            return f"[Instagram Reel by @{creator}: {reel_url}]"
        elif reel_url:
            return f"[Instagram Reel: {reel_url}]"
        elif creator:
            return f"[Instagram Reel by @{creator}]"
        return "[Instagram Reel]"

    # 2. Instagram Post / Photo / Carousel (media_share / xma_media_share)
    if "media" in item_type or media_share or (
        xma and "/p/" in str(getattr(xma, "video_url", "")).lower()
    ):
        creator = ""
        post_url = ""
        caption = ""
        if xma:
            creator = str(getattr(xma, "header_title_text", "") or "").strip()
            raw_url = str(getattr(xma, "video_url", "") or "")
            post_url = raw_url.split("?")[0] if raw_url else ""
            caption = str(getattr(xma, "title", "") or "").strip()
        elif media_share:
            m_user = getattr(media_share, "user", None)
            creator = str(getattr(m_user, "username", "") or "").strip()
            m_code = str(getattr(media_share, "code", "") or "").strip()
            post_url = (
                f"https://www.instagram.com/p/{m_code}/" if m_code else ""
            )
            caption = str(
                getattr(media_share, "caption_text", "") or ""
            ).strip()

        details = []
        if creator:
            details.append(f"by @{creator}")
        if caption:
            details.append(f'"{caption[:40]}"')
        detail_str = f" ({' '.join(details)})" if details else ""

        if post_url:
            return f"[Instagram Post{detail_str}: {post_url}]"
        return f"[Instagram Post{detail_str}]"

    # 3. Instagram Story share
    if "story" in item_type or getattr(msg, "story_share", None) or getattr(
        msg, "reel_share", None
    ):
        return "[Instagram Story share]"

    # 4. Voice message
    if (
        "voice" in item_type
        or "audio" in item_type
        or getattr(msg, "voice_media", None)
    ):
        return "[Voice message]"

    return (
        f"[{item_type.replace('_', ' ').capitalize()}]"
        if item_type
        else "[Media attachment]"
    )


class InstagramService:
    """
    Core Instagram Service handling authentication, API calls, story monitoring,
    and background DM polling.
    """

    _instance: Optional["InstagramService"] = None
    _instance_lock = threading.Lock()

    @classmethod
    def instance(cls) -> "InstagramService":
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = InstagramService()
            return cls._instance

    def __init__(self) -> None:
        self._client: Optional[Client] = None
        self._running: bool = False
        self._thread: Optional[threading.Thread] = None
        self._reply_callback: Optional[Callable[[str, str, str, bool], Optional[str]]] = None
        self._auto_threads: Set[str] = set()
        self._last_processed_msgs: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._authenticated: bool = False
        self._invalidated_sessionid: Optional[str] = None
        self._browser_worker: Optional[BrowserInstagramWorker] = None
        self._last_login_attempt_time: float = 0.0
        self._LOGIN_COOLDOWN_SECONDS: float = 180.0

    def mark_session_expired(self, reason: str = "") -> None:
        """Marks the current session as unauthenticated/expired without triggering auto-login."""
        self._authenticated = False
        try:
            cfg = load_unified_config()
            sid = str(cfg.get("instagram_sessionid", "")).strip()
            if sid and not sid.startswith("YOUR_"):
                self._invalidated_sessionid = sid
            if cfg.get("instagram_browser_authenticated"):
                save_unified_config({"instagram_browser_authenticated": False})
        except Exception:
            pass
        if reason:
            ig_log(f"[Auth Engine] Session marked unauthenticated: {reason}")

    def is_authenticated(self) -> bool:
        """Checks if the Instagram session is active and authenticated."""
        if self._authenticated:
            return True
        try:
            cfg = load_unified_config()
            sid = str(cfg.get("instagram_sessionid", "")).strip()
            if self._invalidated_sessionid and sid == self._invalidated_sessionid:
                return False
            has_sid = bool(sid and not sid.startswith("YOUR_"))
            is_auth = bool(cfg.get("instagram_browser_authenticated", False))
            has_profile = BROWSER_PROFILE_DIR.exists() and (
                (BROWSER_PROFILE_DIR / "Default").exists()
                or (BROWSER_PROFILE_DIR / "prefs.js").exists()
            )
            if has_sid and is_auth and has_profile:
                self._authenticated = True
                return True
        except Exception:
            pass
        return False

    def is_browser_ready(self) -> bool:
        """Checks if persistent browser profile exists or valid sessionid is available in config."""
        try:
            cfg = load_unified_config()
            sid = str(cfg.get("instagram_sessionid", "")).strip()
            if sid and not sid.startswith("YOUR_"):
                return True
            if BROWSER_PROFILE_DIR.exists() and (
                (BROWSER_PROFILE_DIR / "Default").exists()
                or (BROWSER_PROFILE_DIR / "prefs.js").exists()
            ):
                return True
            return False
        except Exception:
            return False

    def stop_browser_worker(self) -> None:
        """Cleanly stops the browser worker thread and terminates its browser process."""
        with self._lock:
            if self._browser_worker:
                self._browser_worker.running = False
                try:
                    self._browser_worker.q.put(None)
                except Exception:
                    pass
                self._browser_worker = None
        time.sleep(0.5)
        kill_browser_processes()

    def ensure_authenticated(
        self, force_relogin: bool = False, headless: bool = False
    ) -> bool:
        """
        Guarantees that Instagram is authenticated before any action or polling loop runs.
        Automatically launches browser login automation with Gemini Vision CAPTCHA solving
        and 2FA handling when expired or unauthenticated.
        Enforces a cooldown when login is dismissed or unconfirmed to prevent looping popup windows.
        """
        global _login_active, _login_completed_event
        now = time.time()
        if not force_relogin:
            if self.is_authenticated():
                return True
            if (now - self._last_login_attempt_time) < self._LOGIN_COOLDOWN_SECONDS:
                remaining = int(
                    self._LOGIN_COOLDOWN_SECONDS - (now - self._last_login_attempt_time)
                )
                ig_log(
                    f"[Auth Engine] Login cooldown active ({remaining}s remaining). Skipping automatic Chrome popup."
                )
                return False

        with _auth_lock:
            if _login_active:
                ig_log(
                    "Instagram login automation is already in progress. Waiting for completion..."
                )
                _login_completed_event.wait(timeout=180.0)
                return self._authenticated

            if not force_relogin and self.is_authenticated():
                return True

            _login_active = True
            _login_completed_event.clear()

        try:
            self._last_login_attempt_time = time.time()
            ig_log(
                "[Auth Engine] Instagram authentication required or session expired. Initiating autonomous login..."
            )
            speak_native(
                "Instagram session requires authentication. Starting automated login..."
            )

            self.stop_browser_worker()
            kill_browser_processes()
            time.sleep(1.0)

            success = launch_browser_login(headless=headless)

            if success:
                self._authenticated = True
                self._invalidated_sessionid = None
                _, p = self.load_credentials()
                if self._client and p.startswith("sessionid:"):
                    try:
                        sid = p.replace("sessionid:", "").strip()
                        user_match = re.search(r"^\d+", sid)
                        user_id = user_match.group() if user_match else ""
                        if self._client.settings is None:
                            self._client.settings = {}

                        self._client.settings["cookies"] = {
                            "sessionid": sid,
                            "ds_user_id": user_id,
                        }
                        self._client.init()
                        self._client.login_by_sessionid(sid)
                    except Exception as ex:
                        ig_log(f"API client session refresh notice: {ex}")

                self.get_browser_worker()
                ig_log(
                    "[Auth Engine] Instagram autonomous login completed successfully!"
                )
                return True
            else:
                self._authenticated = False
                self._last_login_attempt_time = time.time()
                ig_log("[Auth Engine] Instagram autonomous login did not complete (cooldown initiated).")
                return False
        finally:
            with _auth_lock:
                _login_active = False
                _login_completed_event.set()

    def get_browser_worker(self) -> Optional[BrowserInstagramWorker]:
        with self._lock:
            if self._browser_worker is None or not self._browser_worker.is_alive():
                self._browser_worker = BrowserInstagramWorker(self)
                self._browser_worker.start()
            return self._browser_worker

    def load_credentials(self) -> Tuple[str, str]:
        """Reads Instagram username and password/sessionid from the unified `insta.json`."""
        try:
            data = load_unified_config()
            username = str(data.get("instagram_username", "")).strip()
            password = str(data.get("instagram_password", "")).strip()
            sessionid = str(data.get("instagram_sessionid", "")).strip()

            if username.startswith("YOUR_"):
                username = ""
            if password.startswith("YOUR_"):
                password = ""
            if sessionid.startswith("YOUR_"):
                sessionid = ""

            if not password:
                acc_pwd = str(data.get("instagram_account_password", "")).strip()
                if not acc_pwd.startswith("YOUR_"):
                    password = acc_pwd

            if sessionid and not password:
                password = f"sessionid:{sessionid}"
            if not username:
                phone_or_email = str(
                    data.get("instagram_phone_number", "")
                    or data.get("instagram_email", "")
                ).strip()
                if not phone_or_email.startswith("YOUR_"):
                    username = phone_or_email
            if sessionid and not username:
                uid = str(data.get("instagram_user_id", "")).strip()
                if not uid.startswith("YOUR_"):
                    username = uid

            return username, password
        except Exception as exc:
            ig_log(f"Error reading credentials: {exc}")
        return "", ""

    def get_client(self, require_auth: bool = True) -> Client:
        with self._lock:
            if self._client is None:
                if not INSTAGRAPI_AVAILABLE:
                    raise RuntimeError(
                        "instagrapi is not installed. Please run 'pip install instagrapi'"
                    )
                self._client = Client()
                self._client.delay_range = [1, 3]

            has_session = bool(
                getattr(self._client, "user_id", None)
                or (
                    getattr(self._client, "settings", None)
                    and isinstance(self._client.settings, dict)
                    and self._client.settings.get("cookies", {}).get("sessionid")
                )
            )
            if require_auth and not has_session:
                self._login_internal()

            return self._client

    def _login_internal(self, auto_browser_fallback: bool = False) -> bool:
        username, password = self.load_credentials()
        if not username or not password:
            if auto_browser_fallback:
                return self.ensure_authenticated(force_relogin=True)
            raise InstagramSessionExpired(
                "Instagram is not authenticated. Credentials or sessionid missing in config/insta.json."
            )

        ig_log(f"Authenticating session for {username}...")
        if self._client is None:
            self._client = Client()
        try:
            if SESSION_PATH.exists():
                try:
                    self._client.load_settings(SESSION_PATH)
                    default_cl = Client()
                    if getattr(default_cl, "user_agent", None):
                        self._client.user_agent = default_cl.user_agent
                    if getattr(default_cl, "app_id", None):
                        self._client.app_id = default_cl.app_id

                    if getattr(self._client, "user_id", None):
                        try:
                            self._client.get_timeline_feed()
                            self._authenticated = True
                            ig_log("Active session verified from cache.")
                            return True
                        except Exception:
                            pass
                except Exception as exc:
                    ig_log(f"Session load notice: {exc}")

            if password.startswith("sessionid:") or (
                len(password) > 40 and "%3A" in password
            ):
                sid = password.replace("sessionid:", "").strip()
                user_match = re.search(r"^\d+", sid)
                user_id = user_match.group() if user_match else ""
                settings = dict(self._client.settings or {})
                settings["cookies"] = {
                    "sessionid": sid,
                    "ds_user_id": user_id,
                }
                self._client.settings = settings
                self._client.init()
                self._client.authorization_data = {
                    "ds_user_id": user_id,
                    "sessionid": sid,
                    "should_use_header_over_cookies": True,
                }
                self._client.private.cookies.set(
                    "ds_user_id", user_id, domain=".instagram.com"
                )
                self._client.private.cookies.set(
                    "sessionid", sid, domain=".instagram.com"
                )
                self._client.private.headers.update(self._client.base_headers)
                self._client.username = username
                try:
                    self._client.login_by_sessionid(sid)
                except Exception as exc:
                    ig_log(
                        f"Injected sessionid cookie rejected/expired: {exc}"
                    )
                    self.mark_session_expired(str(exc))
                    self._client = None
                    raise InstagramSessionExpired(
                        f"Instagram sessionid cookie is expired or unauthorized: {exc}"
                    ) from exc
            else:
                self._client.username = username
                outcome = self._client.bloks_caa_login(username, password)
                raw_str = json.dumps(outcome, default=str)

                if outcome.get("logged_in"):
                    self._client.login_flow()
                elif (
                    "login_wrong_password" in raw_str
                    or "Incorrect password" in raw_str
                    or "password you entered is incorrect" in raw_str
                ):
                    raise RuntimeError(
                        "The password you entered is incorrect. Please double-check your Instagram password."
                    )
                elif (
                    "checkpoint_required" in raw_str
                    or "challenge_required" in raw_str
                ):
                    raise RuntimeError(
                        "Instagram requires a security checkpoint/challenge. Please verify on your phone or use Session ID."
                    )
                else:
                    try:
                        self._client.login(username, password)
                        self._client.get_timeline_feed()
                    except Exception as exc:
                        err_str = str(exc)
                        if "out of date" in err_str.lower() or "CAA login" in err_str:
                            raise RuntimeError(
                                "Instagram login rejected credentials. Please check your username and password, or use Session ID."
                            )
                        raise

            SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
            self._client.dump_settings(SESSION_PATH)
            self._authenticated = True
            ig_log("Instagram authentication successful.")
            return True
        except Exception as exc:
            self._authenticated = False
            ig_log(f"Authentication failure: {exc}")
            if auto_browser_fallback:
                ig_log(
                    "Direct API login failed. Triggering automated browser login fallback..."
                )
                if self.ensure_authenticated(force_relogin=True):
                    return True
            raise

    def set_prompt_callback(
        self, callback: Callable[[str, str, str, bool], Optional[str]]
    ) -> None:
        """Sets the incoming DM callback for voice prompts / auto-responses."""
        self._reply_callback = callback

    def add_auto_thread(self, thread_id: str) -> None:
        self._auto_threads.add(thread_id)
        ig_log(f"Thread {thread_id} added to auto-mode.")

    def load_watched_story_users(self) -> List[str]:
        return _load_watched_story_users()

    def add_watched_story_user(self, username: str) -> str:
        clean = username.lstrip("@").strip().lower()
        if not clean:
            return "Please provide a valid Instagram username."

        watched = self.load_watched_story_users()
        if clean in watched:
            return f"@{clean} is already in your allowed Instagram story watch list."

        watched.append(clean)
        _save_watched_story_users(watched)

        try:
            self.check_watched_stories(announce=False)
        except Exception:
            pass

        msg = f"@{clean} added to allowed Instagram story watch list. Luna will proactively announce when @{clean} posts a new story."
        ig_log(f"[Story Watch] {msg}")
        return msg

    def remove_watched_story_user(self, username: str) -> str:
        clean = username.lstrip("@").strip().lower()
        if not clean:
            return "Please provide a valid Instagram username."

        watched = self.load_watched_story_users()
        if clean not in watched:
            return f"@{clean} is not in your allowed Instagram story watch list."

        watched = [u for u in watched if u != clean]
        _save_watched_story_users(watched)
        msg = f"@{clean} removed from allowed Instagram story watch list."
        ig_log(f"[Story Watch] {msg}")
        return msg

    def list_watched_story_users(self) -> str:
        watched = self.load_watched_story_users()
        if not watched:
            return "No allowed users configured in insta.json. Add handles into insta.json or use action 'watch_story'."
        formatted = ", ".join(f"@{u}" for u in watched)
        return f"Allowed Instagram Story Users ({len(watched)} in insta.json): {formatted}"

    def set_alias(self, alias: str, username: str) -> str:
        alias_clean = (alias or "").strip().lower()
        user_clean = (username or "").lstrip("@").strip()
        if not alias_clean or not user_clean:
            return "Please provide both 'alias' (e.g. 'bro') and 'username' (e.g. 'handle')."

        cfg = load_unified_config()
        aliases = cfg.get("aliases", {})
        if not isinstance(aliases, dict):
            aliases = {}
        aliases[alias_clean] = user_clean

        allowed = cfg.get("allowed_users", [])
        if not isinstance(allowed, list):
            allowed = []
        clean_lower = user_clean.lower()
        if clean_lower not in [str(u).lower() for u in allowed]:
            allowed.append(clean_lower)

        save_unified_config({"aliases": aliases, "allowed_users": allowed})

        msg = f"Instagram alias '{alias_clean}' successfully mapped to @{user_clean} in config/insta.json."
        ig_log(f"[Alias Config] {msg}")
        return msg

    def remove_alias(self, alias: str) -> str:
        alias_clean = (alias or "").strip().lower()
        if not alias_clean:
            return "Please provide an 'alias' to remove."
        cfg = load_unified_config()
        aliases = cfg.get("aliases", {})
        if not isinstance(aliases, dict) or alias_clean not in aliases:
            return f"Alias '{alias_clean}' not found in config/insta.json."
        del aliases[alias_clean]
        save_unified_config({"aliases": aliases})
        msg = f"Instagram alias '{alias_clean}' removed from config/insta.json."
        ig_log(f"[Alias Config] {msg}")
        return msg

    def list_aliases(self) -> str:
        cfg = load_unified_config()
        aliases = cfg.get("aliases", {}) if isinstance(cfg, dict) else {}
        if not aliases:
            return "No Instagram aliases currently configured in config/insta.json."
        lines = [f"- '{k}' -> @{v}" for k, v in aliases.items()]
        return f"Configured Instagram Aliases ({len(aliases)} in config/insta.json):\n" + "\n".join(
            lines
        )

    def check_watched_stories(
        self, ctx: Any = None, announce: bool = True
    ) -> List[Dict[str, Any]]:
        """
        Scans all allowed story watch users for newly posted Instagram stories.
        Persists detected stories into `insta.db` and dispatches proactive voice/HUD alerts.
        """
        watched = self.load_watched_story_users()
        if not watched:
            return []

        seen_cache = _load_seen_stories()
        new_stories_found: List[Dict[str, Any]] = []

        for username in watched:
            story_info: Optional[Dict[str, Any]] = None
            browser_checked = False

            # 1. Try Browser Engine first
            if ctx is not None and self._browser_worker:
                try:
                    res = self._browser_worker.check_story_action(ctx, username)
                    if res is not None:
                        browser_checked = True
                        if res.get("has_story"):
                            story_info = res
                except InstagramSessionExpired:
                    raise
                except Exception as exc:
                    ig_log(f"Browser story check notice for @{username}: {exc}")
            elif self.is_browser_ready():
                try:
                    bw = self.get_browser_worker()
                    if bw:
                        res = bw.execute(bw.check_story_action, username, timeout=25.0)
                        if res is not None:
                            browser_checked = True
                            if res.get("has_story"):
                                story_info = res
                except Exception as exc:
                    ig_log(f"Browser worker story check notice for @{username}: {exc}")

            # 2. Try Instagrapi fallback ONLY if browser was NOT ready or errored
            if not story_info and not browser_checked and INSTAGRAPI_AVAILABLE:
                try:
                    cl = self.get_client(require_auth=True)
                    uid = cl.user_id_from_username(username)
                    user_stories = cl.user_stories(uid)
                    if user_stories:
                        latest = user_stories[0]
                        story_info = {
                            "username": username,
                            "has_story": True,
                            "story_id": str(
                                getattr(latest, "id", getattr(latest, "pk", "active"))
                            ),
                            "story_url": f"https://www.instagram.com/stories/{username}/",
                            "detected_at": time.time(),
                        }
                except Exception as exc:
                    ig_log(f"API story check notice for @{username}: {exc}")

            if story_info and story_info.get("has_story"):
                sid = str(story_info.get("story_id", ""))
                user_seen = seen_cache.get(username, [])
                if sid not in user_seen:
                    user_seen.append(sid)
                    seen_cache[username] = user_seen[-30:]
                    _save_seen_stories(seen_cache)
                    new_stories_found.append(story_info)

                    try:
                        record_insta_story(
                            username=username,
                            story_id=sid,
                            story_url=story_info.get("story_url")
                            or f"https://www.instagram.com/stories/{username}/",
                            has_story=True,
                            detected_at=time.time(),
                            metadata=story_info,
                        )
                    except Exception as sdb_err:
                        ig_log(f"InstaDB story record notice: {sdb_err}")

                    ig_log(
                        f"[Instagram Story Sentry] 📸 New story detected from @{username}!"
                    )
                    if announce:
                        spoken = f"Boss, {username} just posted a new story on Instagram."
                        card_msg = f"📸 @{username} posted a new Instagram story!\nOpen: https://www.instagram.com/stories/{username}/"
                        story_url = (
                            story_info.get("story_url")
                            or f"https://www.instagram.com/stories/{username}/"
                        )
                        speak_native(
                            spoken,
                            sender="INSTAGRAM STORY",
                            message=card_msg,
                            extra={
                                "username": username,
                                "story_url": story_url,
                                "story_id": sid,
                            },
                        )

        return new_stories_found

    # ── Actions ───────────────────────────────────────────────────────────────

    def send_dm(
        self, recipient: str, message_text: str, open_in_browser: bool = True
    ) -> Dict[str, Any]:
        """
        Sends an Instagram Direct Message to a username, alias, or thread ID.
        Optionally launches the chat thread in the user's default browser.
        """
        orig_recipient = recipient.strip()
        recipient = _resolve_instagram_alias(orig_recipient)
        if recipient.lower() != orig_recipient.lstrip("@").strip().lower():
            ig_log(
                f"[InstagramService] Resolved alias '{orig_recipient}' -> @{recipient}"
            )
        recipient = recipient.strip().lstrip("@")

        if not self.is_authenticated():
            raise InstagramSessionExpired("Instagram is not authenticated.")

        if self.is_browser_ready():
            try:
                bw = self.get_browser_worker()
                if bw:
                    ig_log(f"Dispatching send_dm via BrowserEngine to @{recipient}...")
                    return bw.execute(
                        bw.send_dm_action, recipient, message_text, open_in_browser
                    )
            except (InstagramSessionExpired, Exception) as exc:
                err_summary = str(exc).strip().split("\n")[0]
                ig_log(f"Browser send_dm notice: {err_summary}.")
                if isinstance(exc, InstagramSessionExpired) or any(
                    k in err_summary.lower()
                    for k in ("session expired", "not logged in", "login", "auth")
                ):
                    self.mark_session_expired(err_summary)
                    raise InstagramSessionExpired(
                        "Instagram is not authenticated (browser session expired)."
                    ) from exc
                ig_log("Attempting API fallback...")

        try:
            cl = self.get_client(require_auth=True)
        except Exception as exc:
            err_str = str(exc).lower()
            if any(
                k in err_str
                for k in (
                    "login_required",
                    "checkpoint",
                    "challenge",
                    "credentials",
                    "session",
                    "unauthorized",
                )
            ):
                self.mark_session_expired(str(exc))
            raise

        thread_id: Optional[str] = None
        ig_log(f"Sending DM via API to '{recipient}': {message_text[:40]}...")
        clean_recip = re.sub(r"[^\w.]", "", recipient.lower()).strip()

        if recipient.isdigit() and len(recipient) > 10:
            thread_id = recipient
            try:
                cl.direct_send(message_text, thread_ids=[int(thread_id)])
            except Exception as exc:
                ig_log(f"direct_send by thread_id error: {exc}. Trying user fallback...")
                sent = False
                threads = cl.direct_threads(amount=15)
                for t in threads:
                    if t.id == thread_id and t.users:
                        u_name = t.users[0].username
                        if u_name:
                            u_id = cl.user_id_from_username(u_name)
                            cl.direct_send(message_text, user_ids=[int(u_id)])
                            sent = True
                            break
                if not sent:
                    raise
        else:
            sent = False
            try:
                threads = cl.direct_threads(amount=20)
                for t in threads:
                    title_clean = (t.thread_title or "").lower()
                    matches_title = (recipient.lower() in title_clean) or (
                        clean_recip and clean_recip in re.sub(r"[^\w.]", "", title_clean)
                    )
                    matches_user = any(
                        (
                            recipient.lower()
                            in ((u.username or "").lower(), (u.full_name or "").lower())
                        )
                        or (
                            clean_recip
                            and clean_recip in re.sub(r"[^\w.]", "", (u.username or "").lower())
                        )
                        for u in t.users
                    )
                    if matches_title or matches_user:
                        thread_id = t.id
                        cl.direct_send(message_text, thread_ids=[int(thread_id)])
                        sent = True
                        break
            except Exception as ex:
                ig_log(f"Thread search notice: {ex}")

            if not sent:
                if re.match(r"^[a-zA-Z0-9._]+$", recipient):
                    try:
                        user_id = cl.user_id_from_username(recipient)
                        res = cl.direct_send(message_text, user_ids=[int(user_id)])
                        if hasattr(res, "thread_id"):
                            thread_id = str(res.thread_id)
                        sent = True
                    except Exception as exc:
                        ig_log(f"Error resolving username {recipient}: {exc}")
                        raise RuntimeError(
                            f"Could not find or message user @{recipient}: {exc}"
                        )
                else:
                    raise RuntimeError(
                        f"Could not find an active conversation matching '{recipient}'."
                    )

        browser_url = (
            f"https://www.instagram.com/direct/t/{thread_id}/"
            if thread_id
            else "https://www.instagram.com/direct/inbox/"
        )
        if open_in_browser:
            try:
                webbrowser.open(browser_url)
            except Exception as exc:
                ig_log(f"Could not open browser: {exc}")

        try:
            record_insta_message(
                sender="me",
                recipient=recipient,
                content=message_text,
                thread_id=thread_id or f"user_{recipient.lower()}",
                direction="outgoing",
                is_unread=False,
                timestamp=time.time(),
                metadata={"url": browser_url},
            )
        except Exception as exc:
            ig_log(f"InstaDB outgoing DM notice: {exc}")

        return {
            "status": "success",
            "recipient": recipient,
            "thread_id": thread_id,
            "message": message_text,
            "browser_url": browser_url,
        }

    def get_inbox(self, amount: int = 5) -> List[Dict[str, Any]]:
        """Retrieves recent inbox conversations and unread messages."""
        if not self.is_authenticated():
            raise InstagramSessionExpired("Instagram is not authenticated.")

        raw_threads: Optional[List[Dict[str, Any]]] = None

        if self.is_browser_ready():
            try:
                bw = self.get_browser_worker()
                if bw:
                    ig_log("Fetching inbox via BrowserEngine...")
                    raw_threads = bw.execute(bw.get_inbox_action, amount)
            except (InstagramSessionExpired, Exception) as exc:
                err_str = str(exc).lower()
                ig_log(f"Browser get_inbox notice: {exc}.")
                if isinstance(exc, InstagramSessionExpired) or any(
                    k in err_str
                    for k in (
                        "session expired",
                        "not logged in",
                        "login",
                        "auth",
                        "checkpoint",
                    )
                ):
                    self.mark_session_expired(str(exc))
                    raise InstagramSessionExpired(
                        "Instagram is not authenticated (browser session expired)."
                    ) from exc

        if raw_threads:
            # Enrich browser threads with canonical handle and display name
            enriched: List[Dict[str, Any]] = []
            for t in raw_threads:
                tid = str(t.get("thread_id") or "").strip()
                t_info = get_thread_by_id(tid) if tid else None
                handle = (
                    t.get("handle")
                    or (t_info.get("username") if t_info else "")
                    or t.get("sender")
                    or "Unknown"
                )
                dname = (
                    t.get("display_name")
                    or (t_info.get("full_name") if t_info else "")
                    or handle
                )
                enriched.append(
                    {
                        "thread_id": tid,
                        "sender": handle,
                        "handle": handle,
                        "display_name": dname,
                        "users": t.get("users") or [handle],
                        "last_message": t.get("last_message", ""),
                        "sent_by_me": t.get("sent_by_me", False),
                        "is_unread": t.get("is_unread", False),
                        "timestamp": t.get("timestamp"),
                        "url": t.get(
                            "url", f"https://www.instagram.com/direct/t/{tid}/"
                        ),
                    }
                )
            return enriched

        try:
            cl = self.get_client(require_auth=True)
            threads = cl.direct_threads(amount=amount)
            results: List[Dict[str, Any]] = []
            my_user_id = str(cl.user_id) if hasattr(cl, "user_id") else ""

            for t in threads:
                last_msg = t.messages[0] if t.messages else None
                first_u = t.users[0] if t.users else None
                sender_u = str(first_u.username or "Unknown") if first_u else "Unknown"
                sender_fn = getattr(first_u, "full_name", "") if first_u else ""
                sender_pk = str(getattr(first_u, "pk", "")) if first_u else ""
                tid = str(t.id)

                record_thread(tid, sender_u, sender_fn, sender_pk)

                text = (
                    last_msg.text
                    if last_msg and last_msg.text
                    else "[Media / Non-text message]"
                )
                is_me = (
                    str(last_msg.user_id) == my_user_id if last_msg else False
                )

                results.append(
                    {
                        "thread_id": tid,
                        "sender": sender_u,
                        "handle": sender_u,
                        "display_name": sender_fn or sender_u,
                        "users": [u.username for u in t.users],
                        "last_message": text,
                        "sent_by_me": is_me,
                        "is_unread": getattr(t, "is_unread", False),
                        "timestamp": last_msg.timestamp.isoformat()
                        if last_msg
                        and hasattr(last_msg, "timestamp")
                        and last_msg.timestamp
                        else None,
                        "url": f"https://www.instagram.com/direct/t/{t.id}/",
                    }
                )
            return results
        except Exception as exc:
            ig_log(f"Instagrapi get_inbox error: {exc}")
            raise

    def get_thread_messages(
        self,
        recipient_or_thread_id: str,
        amount: int = 10,
    ) -> Dict[str, Any]:
        """
        Retrieves recent chronological messages from a specific conversation thread with a user or thread ID.
        Resolves aliases (e.g. 'sister' -> 'invisibleinreallife') and maps usernames to numeric thread IDs.
        """
        if not self.is_authenticated():
            raise InstagramSessionExpired("Instagram is not authenticated.")

        raw_target = str(recipient_or_thread_id or "").strip()
        resolved_username = _resolve_instagram_alias(raw_target)
        clean_target = resolved_username.lstrip("@").strip()

        tid: Optional[str] = (
            clean_target
            if clean_target.isdigit() and len(clean_target) > 8
            else None
        )
        target_username = clean_target if not tid else ""
        target_display_name = ""

        # 1. Look up cached thread identity in insta.db
        if not tid and target_username:
            t_row = get_thread_by_user(target_username)
            if t_row and t_row.get("thread_id"):
                tid = str(t_row["thread_id"])
                target_username = t_row.get("username") or target_username
                target_display_name = t_row.get("full_name") or ""
            else:
                t_row_alias = get_thread_by_user(raw_target)
                if t_row_alias and t_row_alias.get("thread_id"):
                    tid = str(t_row_alias["thread_id"])
                    target_username = (
                        t_row_alias.get("username") or target_username
                    )
                    target_display_name = t_row_alias.get("full_name") or ""
        elif tid:
            t_row = get_thread_by_id(tid)
            if t_row:
                target_username = t_row.get("username") or target_username
                target_display_name = t_row.get("full_name") or ""

        # 2. Try Instagrapi API retrieval
        messages: List[Dict[str, Any]] = []
        try:
            cl = self.get_client(require_auth=True)
            my_user_id = str(cl.user_id) if hasattr(cl, "user_id") else ""

            # If tid not known yet, scan recent direct_threads to discover it
            if not tid and target_username:
                threads = cl.direct_threads(amount=20)
                for t in threads:
                    u_names = [
                        str(u.username or "").lower()
                        for u in t.users
                        if getattr(u, "username", None)
                    ]
                    f_names = [
                        (getattr(u, "full_name", "") or "").lower()
                        for u in t.users
                    ]
                    first_u = t.users[0] if t.users else None
                    if first_u and getattr(first_u, "username", None):
                        record_thread(
                            str(t.id),
                            str(first_u.username),
                            getattr(first_u, "full_name", ""),
                            str(getattr(first_u, "pk", "")),
                        )
                    if (
                        target_username.lower() in u_names
                        or target_username.lower() in f_names
                    ):
                        tid = str(t.id)
                        matching_u = t.users[0]
                        target_username = str(matching_u.username or target_username)
                        target_display_name = (
                            getattr(matching_u, "full_name", "") or ""
                        )
                        break

            if tid:
                raw_msgs = cl.direct_messages(int(tid), amount=amount)
                for m in reversed(raw_msgs):
                    m_text = _extract_message_text(m)

                    is_me = str(getattr(m, "user_id", "")) == my_user_id
                    m_ts = getattr(m, "timestamp", None)
                    iso_time = (
                        m_ts.isoformat()
                        if m_ts and hasattr(m_ts, "isoformat")
                        else ""
                    )

                    messages.append(
                        {
                            "sender": "me" if is_me else target_username,
                            "display_name": "You"
                            if is_me
                            else (target_display_name or target_username),
                            "text": m_text,
                            "sent_by_me": is_me,
                            "timestamp": iso_time,
                            "message_id": str(getattr(m, "id", "")),
                        }
                    )

                return {
                    "thread_id": tid,
                    "username": target_username,
                    "display_name": target_display_name,
                    "messages": messages,
                }
        except Exception as api_err:
            ig_log(
                f"Instagrapi get_thread_messages notice: {api_err}. Trying browser worker..."
            )

        # 3. BrowserEngine fallback
        if self.is_browser_ready():
            try:
                bw = self.get_browser_worker()
                if bw:
                    b_msgs = bw.execute(
                        bw.get_thread_messages_action,
                        tid or "",
                        target_username or raw_target,
                        amount,
                    )
                    if b_msgs:
                        return {
                            "thread_id": tid or "",
                            "username": target_username or raw_target,
                            "display_name": target_display_name,
                            "messages": b_msgs,
                        }
            except Exception as b_err:
                ig_log(f"Browser get_thread_messages error: {b_err}")

        # 4. Fallback to local SQLite insta.db
        db_msgs = get_insta_db().get_recent_messages(
            limit=amount,
            sender=target_username or clean_target,
            thread_id=tid,
        )
        return {
            "thread_id": tid or "",
            "username": target_username or raw_target,
            "display_name": target_display_name,
            "messages": [
                {
                    "sender": m.get("sender"),
                    "text": m.get("content"),
                    "sent_by_me": m.get("direction") == "outgoing",
                    "timestamp": m.get("created_at"),
                }
                for m in reversed(db_msgs)
            ],
        }

    def post_photo(
        self, image_path: str, caption: str = "", open_in_browser: bool = True
    ) -> Dict[str, Any]:
        """Directly publishes a photo to the Instagram feed and opens it in the browser."""
        p = Path(image_path).resolve()
        if not p.exists():
            raise FileNotFoundError(f"Image file does not exist: {image_path}")

        cl = self.get_client(require_auth=True)
        ig_log(f"Uploading photo {p.name} with caption: {caption[:40]}...")

        media = cl.photo_upload(p, caption=caption)
        code = getattr(media, "code", None)
        post_url = (
            f"https://www.instagram.com/p/{code}/"
            if code
            else f"https://www.instagram.com/{cl.username}/"
        )

        if open_in_browser:
            try:
                webbrowser.open(post_url)
            except Exception as exc:
                ig_log(f"Could not open browser: {exc}")

        return {
            "status": "success",
            "media_id": str(getattr(media, "id", "")),
            "code": code,
            "post_url": post_url,
            "caption": caption,
        }

    def post_reel(
        self,
        video_path: str,
        caption: str = "",
        thumbnail_path: Optional[str] = None,
        open_in_browser: bool = True,
    ) -> Dict[str, Any]:
        """Directly publishes a video/Reel to Instagram and opens it in the browser."""
        p = Path(video_path).resolve()
        if not p.exists():
            raise FileNotFoundError(f"Video file does not exist: {video_path}")

        cl = self.get_client(require_auth=True)
        ig_log(f"Uploading Reel {p.name} with caption: {caption[:40]}...")

        thumb = (
            Path(thumbnail_path).resolve()
            if thumbnail_path and Path(thumbnail_path).exists()
            else None
        )
        if thumb:
            media = cl.clip_upload(p, caption=caption, thumbnail=thumb)
        else:
            media = cl.clip_upload(p, caption=caption)
        code = getattr(media, "code", None)
        reel_url = (
            f"https://www.instagram.com/reel/{code}/"
            if code
            else f"https://www.instagram.com/{cl.username}/"
        )

        if open_in_browser:
            try:
                webbrowser.open(reel_url)
            except Exception as exc:
                ig_log(f"Could not open browser: {exc}")

        return {
            "status": "success",
            "media_id": str(getattr(media, "id", "")),
            "code": code,
            "reel_url": reel_url,
            "caption": caption,
        }

    def get_user_profile(self, username: str) -> Dict[str, Any]:
        """Looks up profile metrics and details for any handle and persists to `insta.db`."""
        cl = self.get_client(require_auth=True)
        username = _resolve_instagram_alias(username.strip())
        username = username.strip().lstrip("@")
        user = cl.user_info_by_username(username)
        prof = {
            "username": user.username,
            "full_name": user.full_name,
            "bio": user.biography,
            "followers": user.follower_count,
            "following": user.following_count,
            "posts_count": user.media_count,
            "is_verified": user.is_verified,
            "profile_pic_url": str(user.profile_pic_url_hd or user.profile_pic_url),
            "url": f"https://www.instagram.com/{user.username}/",
        }
        try:
            record_insta_profile(
                username=user.username,
                full_name=user.full_name,
                bio=user.biography,
                followers_count=user.follower_count,
                following_count=user.following_count,
                posts_count=user.media_count,
                is_verified=user.is_verified,
                profile_pic_url=str(user.profile_pic_url_hd or user.profile_pic_url),
                url=f"https://www.instagram.com/{user.username}/",
            )
        except Exception:
            pass
        return prof

    # ── Polling Daemon ────────────────────────────────────────────────────────

    def start_daemon(self) -> None:
        """Starts the background DM and Story listener (BrowserEngine or Instagrapi)."""
        if self._running:
            ig_log("Instagram daemon already running.")
            return

        self._running = True

        if self.is_browser_ready():
            self.get_browser_worker()
            ig_log("Instagram BrowserEngine daemon started.")
            return

        if not INSTAGRAPI_AVAILABLE:
            ig_log(
                "instagrapi not installed and browser profile not found. Background listener skipped."
            )
            return

        self._thread = threading.Thread(target=self._daemon_loop, daemon=True)
        self._thread.start()
        ig_log("Instagram Instagrapi background daemon started.")

    def stop_daemon(self) -> None:
        """Stops the background DM and Story listener."""
        self._running = False
        with self._lock:
            if self._browser_worker:
                self._browser_worker.running = False
                try:
                    self._browser_worker.q.put_nowait(None)
                except Exception:
                    pass
                self._browser_worker = None
        ig_log("Instagram background daemon stopped.")

    def _daemon_loop(self) -> None:
        try:
            cl = self.get_client(require_auth=True)
        except Exception as exc:
            ig_log(f"Daemon initialization halted: {exc}")
            self._running = False
            return

        POLL_INTERVAL = 35
        STORY_POLL_INTERVAL = 120
        last_story_poll = 0.0
        is_baseline_run = True

        while self._running:
            try:
                try:
                    known_hashes = get_known_insta_message_hashes()
                except Exception as idb_err:
                    ig_log(f"[API Daemon] Warning loading insta.db hashes: {idb_err}")
                    known_hashes = set()

                threads = cl.direct_threads(amount=10)
                my_user_id = str(cl.user_id) if hasattr(cl, "user_id") else ""

                for thread in threads:
                    first_u = thread.users[0] if thread.users else None
                    sender_username = (
                        str(first_u.username)
                        if (first_u and first_u.username)
                        else "Unknown"
                    )
                    sender_fullname = getattr(first_u, "full_name", "") or ""
                    sender_uid = str(getattr(first_u, "pk", "")) if first_u else ""
                    tid = str(thread.id)

                    record_thread(
                        tid, sender_username, sender_fullname, sender_uid
                    )

                    messages_to_record: List[Dict[str, Any]] = []
                    new_incoming_messages: List[str] = []

                    thread_msgs = thread.messages or []
                    last_watermark_id, last_watermark_ts = get_thread_watermark(tid)

                    for msg in reversed(thread_msgs):
                        m_text = _extract_message_text(msg).strip()
                        if not m_text:
                            continue
                        msg_id = str(getattr(msg, "id", "") or "")
                        msg_ts = float(getattr(msg, "timestamp", 0.0) or 0.0)

                        is_me = str(getattr(msg, "user_id", "")) == my_user_id
                        m_sender = "me" if is_me else sender_username
                        m_dir = "outgoing" if is_me else "incoming"

                        # Check persistent high-watermark
                        if last_watermark_id and msg_id == last_watermark_id:
                            continue
                        if (
                            last_watermark_ts > 0.0
                            and msg_ts > 0.0
                            and msg_ts <= last_watermark_ts
                        ):
                            continue

                        keys_to_check = normalize_msg_keys(
                            m_sender, m_text, thread_id=tid
                        )
                        is_known = any(k in known_hashes for k in keys_to_check)

                        if not is_known:
                            messages_to_record.append(
                                {
                                    "sender": m_sender,
                                    "recipient": "me" if not is_me else sender_username,
                                    "content": m_text,
                                    "thread_id": tid,
                                    "direction": m_dir,
                                    "is_unread": not is_me,
                                    "timestamp": msg_ts or time.time(),
                                    "message_id": msg_id or None,
                                    "metadata": {
                                        "thread_id": tid,
                                        "message_id": msg_id,
                                        "source": "instagrapi_daemon",
                                    },
                                }
                            )
                            known_hashes.update(keys_to_check)
                            if not is_me:
                                new_incoming_messages.append(m_text)

                    if messages_to_record:
                        try:
                            record_messages_batch(messages_to_record)
                            ig_log(
                                f"[API Daemon] Stored {len(messages_to_record)} messages into insta.db for @{sender_username}."
                            )
                        except Exception as exc:
                            ig_log(
                                f"[API Daemon] Error saving messages to insta.db: {exc}"
                            )

                    # Update persistent watermark and in-memory cache
                    if thread_msgs:
                        top_msg = thread_msgs[0]
                        top_id = str(getattr(top_msg, "id", "") or "")
                        top_ts = float(
                            getattr(top_msg, "timestamp", 0.0) or time.time()
                        )
                        set_thread_watermark(tid, top_id, top_ts)
                        self._last_processed_msgs[tid] = top_id

                    # Acknowledge to Instagram server so messages do not stay 'unseen'
                    if getattr(thread, "is_unread", False) or new_incoming_messages:
                        try:
                            numeric_tid = int(tid) if tid.isdigit() else None
                            if numeric_tid is not None:
                                cl.direct_send_seen(numeric_tid)
                        except Exception as seen_err:
                            ig_log(
                                f"[API Daemon] Notice: direct_send_seen for thread {tid}: {seen_err}"
                            )

                    is_cold_thread = (
                        last_watermark_id is None and last_watermark_ts == 0.0
                    )
                    if is_baseline_run and is_cold_thread:
                        continue

                    if new_incoming_messages:
                        num_new = len(new_incoming_messages)
                        latest_text = new_incoming_messages[-1]
                        ig_log(
                            f"[API Daemon] Fresh incoming DM(s) from @{sender_username}: {num_new} message(s)"
                        )

                        for m_txt in new_incoming_messages:
                            try:
                                # from decision.timeline_tracker import record_message
                                # record_message(
                                #     platform="instagram",
                                #     sender=sender_username,
                                #     content=m_txt,
                                #     direction="incoming",
                                #     recipient="Boss",
                                #     metadata={"thread_id": tid},
                                # )
                                pass
                            except Exception:
                                pass

                        if self._reply_callback:
                            is_auto = tid in self._auto_threads
                            ai_response = self._reply_callback(
                                tid, sender_username, latest_text, is_auto
                            )
                            if ai_response:
                                ig_log(
                                    f"Auto-replying to @{sender_username}: {ai_response[:40]}..."
                                )
                                cl.direct_send(ai_response, thread_ids=[int(tid)])
                        else:
                            try:
                                if num_new == 1:
                                    if "[Instagram Reel" in latest_text:
                                        spoken = f"You received an Instagram Reel from {sender_username}."
                                        card_msg = f"🎬 Instagram Reel from @{sender_username}:\n{latest_text}"
                                    elif "[Instagram Post" in latest_text:
                                        spoken = f"You received an Instagram Post from {sender_username}."
                                        card_msg = f"📷 Instagram Post from @{sender_username}:\n{latest_text}"
                                    elif "[Voice message]" in latest_text:
                                        spoken = f"You received a voice message from {sender_username}."
                                        card_msg = f"🎤 Voice message from @{sender_username}."
                                    else:
                                        spoken = f"You received an Instagram message from {sender_username}: {latest_text[:60]}"
                                        card_msg = f"💬 Instagram DM from @{sender_username}:\n{latest_text}"
                                else:
                                    spoken = f"You received {num_new} new Instagram messages from {sender_username}. Latest: {latest_text[:60]}"
                                    bullets = "\n".join(
                                        f"• {m[:100]}"
                                        for m in new_incoming_messages[-5:]
                                    )
                                    card_msg = f"💬 {num_new} new Instagram DMs from @{sender_username}:\n{bullets}"

                                speak_native(
                                    text=spoken,
                                    sender=f"@{sender_username} (Instagram)",
                                    message=card_msg,
                                    extra={
                                        "source": "instagram_dm",
                                        "sender": sender_username,
                                        "thread_id": tid,
                                        "new_messages_count": num_new,
                                        "timestamp": time.time(),
                                    },
                                )
                            except Exception as exc:
                                ig_log(f"Voice alert notice: {exc}")

                        time.sleep(1)

                if is_baseline_run:
                    is_baseline_run = False
                    ig_log(
                        "[API Daemon] Inbox baseline established. Listening for fresh messages."
                    )

                try:
                    pending = cl.direct_pending_inbox()
                    for t in pending:
                        sender_name = t.users[0].username if t.users else "Unknown"
                        ig_log(f"Auto-approving incoming request from @{sender_name}")
                        cl.direct_pending_approve(int(t.id))
                        time.sleep(1)
                except Exception:
                    pass

                now = time.time()
                if now - last_story_poll >= STORY_POLL_INTERVAL and self._running:
                    last_story_poll = now
                    try:
                        self.check_watched_stories(announce=True)
                    except Exception as s_err:
                        ig_log(f"Story polling cycle notice: {s_err}")

            except Exception as exc:
                err_str = str(exc).lower()
                ig_log(f"Polling cycle error: {exc}")
                if "429" in err_str or "too many requests" in err_str:
                    ig_log("Instagram rate limit (429) hit. Pausing for 60s cooldown...")
                    time.sleep(60)
                elif "login_required" in err_str:
                    ig_log(
                        "Session expired (login_required). Resetting auth flag for refresh..."
                    )
                    self._authenticated = False
                    time.sleep(30)

            time.sleep(POLL_INTERVAL)
