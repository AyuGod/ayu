"""
connections/instagram/browser/worker.py
═══════════════════════════════════════════════════════════════════════════════
Persistent Playwright Chromium browser worker thread.
Handles story inspection, direct message DOM automation, inbox parsing,
delta message detection, and live background polling.
"""

from __future__ import annotations

import queue
import re
import threading
import time
import webbrowser
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from ..config import (
    BROWSER_PROFILE_DIR,
    _find_config_path,
    _resolve_instagram_alias,
    ig_log,
    load_unified_config,
    save_unified_config,
)
from ..database import (
    get_known_insta_message_hashes,
    get_thread_by_id,
    get_thread_watermark,
    normalize_msg_keys,
    record_insta_message,
    record_messages_batch,
    record_thread,
    set_thread_watermark,
)
from ..exceptions import InstagramSessionExpired
from ..utils import speak_native
from .launcher import launch_instagram_browser_context


class BrowserInstagramWorker(threading.Thread):
    """
    Dedicated worker thread managing a persistent Playwright Chromium browser.
    Runs headless in the background to handle inbox polling, story checks, and DM sending.
    """

    def __init__(self, service: Any) -> None:
        super().__init__(name="IGBrowserWorker", daemon=True)
        self.service = service
        self.q: queue.Queue[Any] = queue.Queue()
        self.running: bool = True
        self._last_processed_msgs: dict[str, str] = {}
        self._thread_seen_signatures: dict[str, set[str]] = {}
        self._has_initialized_baseline: bool = False

    def execute(self, fn: Callable[..., Any], *args: Any, timeout: float = 45.0) -> Any:
        fut: Future[Any] = Future()
        self.q.put((fn, args, fut))
        return fut.result(timeout=timeout)

    def is_browser_logged_in(self, ctx: Any) -> bool:
        try:
            cookies = ctx.cookies("https://www.instagram.com")
            cookie_map = {
                c["name"]: c["value"]
                for c in cookies
                if (
                    (d := str(c.get("domain", "")).lower().lstrip(".")) == "instagram.com"
                    or d.endswith(".instagram.com")
                )
                and str(c.get("value", "")).strip()
            }
            if "sessionid" not in cookie_map or "ds_user_id" not in cookie_map:
                return False
            for p in ctx.pages:
                u = (p.url or "").lower()
                if any(
                    k in u
                    for k in ("/accounts/login", "two_step", "two_factor", "/challenge")
                ):
                    return False
            return True
        except Exception:
            return False

    def run(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            ig_log("Playwright not installed; browser worker aborted.")
            return

        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        ig_log("BrowserInstagramWorker starting Chromium engine...")

        while self.running:
            needs_login = False
            try:
                with sync_playwright() as p:
                    try:
                        ctx = launch_instagram_browser_context(
                            p,
                            BROWSER_PROFILE_DIR,
                            headless=True,
                            viewport={"width": 1280, "height": 800},
                        )
                    except Exception as exc:
                        ig_log(f"Failed to launch browser context: {exc}")
                        return

                    injected_cookies = False
                    if not self.is_browser_logged_in(ctx):
                        try:
                            cfg = load_unified_config()
                            sid = str(cfg.get("instagram_sessionid", "")).strip()
                            uid = str(cfg.get("instagram_user_id", "")).strip()
                            if sid and not sid.startswith("YOUR_"):
                                cookies_to_add = [
                                    {
                                        "name": "sessionid",
                                        "value": sid,
                                        "domain": ".instagram.com",
                                        "path": "/",
                                        "httpOnly": True,
                                        "secure": True,
                                    }
                                ]
                                if uid and not uid.startswith("YOUR_"):
                                    cookies_to_add.append(
                                        {
                                            "name": "ds_user_id",
                                            "value": str(uid),
                                            "domain": ".instagram.com",
                                            "path": "/",
                                            "secure": True,
                                        }
                                    )
                                ctx.add_cookies(cookies_to_add)
                                injected_cookies = True
                                ig_log(
                                    "BrowserInstagramWorker: Auto-injected session cookies from unified config."
                                )
                        except Exception as ex:
                            ig_log(f"BrowserInstagramWorker cookie injection notice: {ex}")

                    if injected_cookies and self.is_browser_logged_in(ctx):
                        try:
                            verify_page = ctx.pages[0] if ctx.pages else ctx.new_page()
                            verify_page.goto(
                                "https://www.instagram.com/",
                                timeout=20000,
                                wait_until="domcontentloaded",
                            )
                            verify_page.wait_for_timeout(1500)
                        except Exception as vex:
                            ig_log(f"BrowserInstagramWorker cookie verification notice: {vex}")

                    if not self.is_browser_logged_in(ctx):
                        ig_log(
                            "BrowserInstagramWorker: Session not authenticated or injected cookies expired. Waiting for explicit user login."
                        )
                        try:
                            self.service.mark_session_expired("Browser session/cookies invalid or expired")
                        except Exception:
                            pass
                        try:
                            ctx.close()
                        except Exception:
                            pass
                        break
                    else:
                        if injected_cookies:
                            try:
                                self.service._authenticated = True
                                self.service._invalidated_sessionid = None
                                if not load_unified_config().get("instagram_browser_authenticated"):
                                    save_unified_config({"instagram_browser_authenticated": True})
                            except Exception:
                                pass

                        last_poll_time = 0.0
                        last_story_poll_time = 0.0
                        last_insta_mtime = 0.0
                        POLL_INTERVAL = 35

                        while self.running:
                            # 1. Process pending action requests from the queue
                            try:
                                task = self.q.get(timeout=2.0)
                                if task is None:
                                    if not self.running:
                                        break
                                    continue

                                if isinstance(task, tuple):
                                    fn = task[0]
                                    args = task[1] if len(task) > 1 else ()
                                    fut = task[2] if len(task) > 2 else None
                                    try:
                                        res = fn(ctx, *args)
                                        if fut and not fut.done():
                                            fut.set_result(res)
                                    except Exception as err:
                                        if fut and not fut.done():
                                            fut.set_exception(err)
                                elif isinstance(task, dict):
                                    fn = task.get("fn")
                                    args = task.get("args", ())
                                    kwargs = task.get("kwargs", {})
                                    res_box = task.get("res_box")
                                    evt = task.get("evt")
                                    try:
                                        res = (
                                            fn(ctx, *args, **kwargs)
                                             if callable(fn)
                                            else None
                                        )
                                        if res_box is not None:
                                            res_box["result"] = res
                                            res_box["success"] = True
                                    except Exception as err:
                                        if res_box is not None:
                                            res_box["error"] = err
                                            res_box["success"] = False
                                    finally:
                                        if evt:
                                            evt.set()
                            except queue.Empty:
                                pass

                            now = time.time()
                            story_poll_interval = 60

                            # 2. Check for manual inbox polling trigger & poll interval in insta.json
                            active_cfg_path = _find_config_path()
                            if active_cfg_path.exists():
                                try:
                                    mtime = active_cfg_path.stat().st_mtime
                                    if mtime > last_insta_mtime:
                                        last_insta_mtime = mtime
                                        insta_cfg = load_unified_config()
                                        story_poll_interval = int(
                                            insta_cfg.get("poll_interval_seconds", 60)
                                        )
                                        if insta_cfg.get("manual_check_pending"):
                                            ig_log(
                                                "[Browser Worker] Manual inbox poll triggered via insta.json..."
                                            )
                                            self._poll_inbox(ctx)
                                            save_unified_config(
                                                {"manual_check_pending": False}
                                            )
                                except Exception:
                                    pass

                            # Periodic inbox poll
                            if now - last_poll_time >= POLL_INTERVAL and self.running:
                                last_poll_time = now
                                try:
                                    _ = ctx.pages
                                    self._poll_inbox(ctx)
                                except Exception as exc:
                                    err_low = str(exc).lower()
                                    if any(k in err_low for k in ("epipe", "broken pipe", "target closed", "browser has been closed", "connection closed")):
                                        ig_log(f"Browser context transport lost ({exc}); recycling worker context...")
                                        break
                                    ig_log(f"Browser inbox polling notice: {exc}")

                            # 3. Check if it's time for watched stories polling
                            if (
                                now - last_story_poll_time >= story_poll_interval
                                and self.running
                            ):
                                last_story_poll_time = now
                                try:
                                    _ = ctx.pages
                                    if self.is_browser_logged_in(ctx):
                                        self.service.check_watched_stories(
                                            ctx=ctx, announce=True
                                        )
                                    else:
                                        raise InstagramSessionExpired(
                                            "Browser profile not logged in during story poll."
                                        )
                                except InstagramSessionExpired as sex:
                                    ig_log(
                                        f"[Browser Worker] Story poll detected expired session: {sex}."
                                    )
                                    try:
                                        ctx.close()
                                    except Exception:
                                        pass
                                    needs_login = True
                                    break
                                except Exception as exc:
                                    err_low = str(exc).lower()
                                    if any(k in err_low for k in ("epipe", "broken pipe", "target closed", "browser has been closed", "connection closed")):
                                        ig_log(f"Browser story poll lost transport ({exc}); recycling worker context...")
                                        break
                                    ig_log(f"Browser story polling notice: {exc}")

                    try:
                        for pg in list(getattr(ctx, "pages", ()) or ()):
                            try:
                                pg.close()
                            except Exception:
                                pass
                        ctx.close()
                    except Exception:
                        pass
            except Exception as exc:
                ig_log(f"Browser worker run loop exception: {exc}")
                if self.running:
                    time.sleep(5.0)

            # Perform login outside sync_playwright to avoid nested driver collisions
            if needs_login and self.running:
                try:
                    self.service.mark_session_expired("Browser session expired during worker polling")
                except Exception:
                    pass
                ig_log(
                    "BrowserInstagramWorker: Session expired. Skipping automatic login; waiting for user-initiated login."
                )
                break

        ig_log("BrowserInstagramWorker stopped.")

    def check_story_action(self, ctx: Any, username: str) -> dict[str, Any] | None:
        clean_user = username.lstrip("@").strip().lower()
        url = f"https://www.instagram.com/stories/{clean_user}/"
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(url, timeout=25000, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            cur_url = (page.url or "").lower()
            if any(
                k in cur_url
                for k in ("/accounts/login", "two_step", "two_factor", "/challenge")
            ):
                raise InstagramSessionExpired(
                    f"Instagram session expired (redirected to {page.url})."
                )
            if f"/stories/{clean_user}/" not in cur_url:
                return {"username": clean_user, "has_story": False}

            # 1. Check if URL contains numeric story ID: /stories/{user}/{story_id}/
            story_id = ""
            url_id_match = re.search(rf"/stories/{re.escape(clean_user)}/(\d+)", cur_url)
            if url_id_match:
                story_id = url_id_match.group(1)

            # 2. Check <time datetime="...">
            if not story_id:
                time_el = page.query_selector("time")
                dt = time_el.get_attribute("datetime") if time_el else None
                if dt:
                    story_id = dt

            # 3. Check clean media filename (ignoring ephemeral CDN query tokens)
            if not story_id:
                media_el = page.query_selector(
                    "section img, section video, article img, article video"
                )
                src = media_el.get_attribute("src") if media_el else None
                if src:
                    clean_file = src.split("?")[0].split("/")[-1]
                    story_id = clean_file if clean_file else "active"
                else:
                    story_id = "active"

            return {
                "username": clean_user,
                "has_story": True,
                "story_id": story_id,
                "story_url": cur_url,
                "detected_at": time.time(),
            }
        except InstagramSessionExpired:
            raise
        except Exception as exc:
            ig_log(f"Story check error for @{clean_user}: {exc}")
            return None

    def get_inbox_action(self, ctx: Any, amount: int = 5) -> list[dict[str, Any]]:
        if not self.is_browser_logged_in(ctx):
            raise InstagramSessionExpired("Instagram browser profile is not logged in.")

        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if "/direct/inbox" not in page.url:
            page.goto(
                "https://www.instagram.com/direct/inbox/",
                timeout=30000,
                wait_until="domcontentloaded",
            )
        else:
            page.reload(wait_until="domcontentloaded", timeout=20000)

        page.wait_for_timeout(2000)
        cur_url = (page.url or "").lower()
        if any(
            k in cur_url
            for k in ("/accounts/login", "two_step", "two_factor", "/challenge")
        ):
            raise InstagramSessionExpired(
                f"Instagram session expired (redirected to {page.url})."
            )

        # Auto-dismiss popups, scraping warnings, not-now, or cancel dialogs
        try:
            for sel in [
                'button:has-text("Dismiss")',
                'div[role="button"]:has-text("Dismiss")',
                'button:has-text("Not Now")',
                'button:has-text("Cancel")',
                'div[role="dialog"] button',
            ]:
                for btn in page.query_selector_all(sel):
                    try:
                        btn.evaluate("el => el.click()")
                        page.wait_for_timeout(250)
                    except Exception:
                        pass
        except Exception:
            pass

        threads: list[dict[str, Any]] = []
        # 1. Check legacy <a> tags
        thread_links = page.query_selector_all('a[href*="/direct/t/"]')
        for link in thread_links[:amount]:
            try:
                href = link.get_attribute("href") or ""
                tid_match = re.search(r"/direct/t/([^/]+)", href)
                tid = tid_match.group(1) if tid_match else ""

                lines = [l.strip() for l in link.inner_text().split("\n") if l.strip()]
                sender = lines[0] if len(lines) > 0 else "Unknown"
                snippet = lines[1] if len(lines) > 1 else ""

                handle = ""
                for l in lines[1:]:
                    hm = re.search(r"^([a-zA-Z0-9._]{2,30})\s*·", l)
                    if hm:
                        handle = hm.group(1).lower()
                        break
                if not handle and re.match(r"^[a-zA-Z0-9._]{2,30}$", sender):
                    handle = sender.lower()

                display_name = sender
                if tid:
                    t_info = get_thread_by_id(tid)
                    if t_info:
                        handle = t_info.get("username") or handle
                        display_name = t_info.get("full_name") or sender
                if handle and tid and handle != sender:
                    record_thread(tid, handle, sender)

                is_me = False
                if snippet.lower().startswith("you:") or "you sent" in snippet.lower():
                    is_me = True
                    snippet = (
                        snippet[4:].strip()
                        if snippet.lower().startswith("you:")
                        else snippet
                    )

                is_unread = "unread" in (link.inner_text() or "").lower() or (
                    link.query_selector(
                        'div[aria-label*="unread" i], span[aria-label*="unread" i]'
                    )
                    is not None
                )

                if not tid:
                    clean_sender = re.sub(
                        r"[^a-zA-Z0-9_\u0900-\u097F]", "", (handle or sender).strip()
                    ).lower()
                    tid = (
                        f"user_{clean_sender}"
                        if clean_sender
                        else f"thread_{len(threads)}"
                    )

                threads.append(
                    {
                        "thread_id": tid,
                        "sender": handle if handle else sender,
                        "display_name": display_name,
                        "handle": handle,
                        "users": [handle if handle else sender],
                        "last_message": snippet,
                        "sent_by_me": is_me,
                        "is_unread": is_unread,
                        "timestamp": None,
                        "url": f"https://www.instagram.com{href}"
                        if href.startswith("/")
                        else href,
                    }
                )
            except Exception as exc:
                ig_log(f"Error parsing thread row: {exc}")

        # 2. Modern Instagram Web: conversations are clickable role="button" elements in sidebar
        if not threads:
            try:
                buttons = page.query_selector_all('div[role="button"]')
                for i, btn in enumerate(buttons):
                    raw = btn.inner_text() or ""
                    if not (
                        ("\n" in raw)
                        and any(
                            k in raw.lower()
                            for k in [
                                "·",
                                "new message",
                                "attachment",
                                "you sent",
                                "you:",
                            ]
                        )
                    ):
                        continue
                    lines = [l.strip() for l in raw.split("\n") if l.strip()]
                    if len(lines) < 2:
                        continue
                    sender = lines[0]
                    if sender.lower() in (
                        "search",
                        "messages",
                        "requests",
                        "your note",
                        "new message",
                    ):
                        continue

                    handle = ""
                    for l in lines[1:]:
                        hm = re.search(r"^([a-zA-Z0-9._]{2,30})\s*·", l)
                        if hm:
                            handle = hm.group(1).lower()
                            break
                    if not handle and re.match(r"^[a-zA-Z0-9._]{2,30}$", sender):
                        handle = sender.lower()

                    snippet = lines[1]
                    is_me = (
                        snippet.lower().startswith("you:")
                        or "you sent" in snippet.lower()
                    )
                    if snippet.lower().startswith("you:"):
                        snippet = snippet[4:].strip()

                    is_unread = "unread" in raw.lower() or (
                        btn.query_selector(
                            'div[aria-label*="unread" i], span[aria-label*="unread" i]'
                        )
                        is not None
                    )

                    tid = ""
                    a_tag = btn.query_selector('a[href*="/direct/t/"]')
                    if a_tag:
                        href = a_tag.get_attribute("href") or ""
                        tid_match = re.search(r"/direct/t/([^/]+)", href)
                        if tid_match:
                            tid = tid_match.group(1)

                    display_name = sender
                    if tid:
                        t_info = get_thread_by_id(tid)
                        if t_info:
                            handle = t_info.get("username") or handle
                            display_name = t_info.get("full_name") or sender
                    if handle and tid and handle != sender:
                        record_thread(tid, handle, sender)

                    if not tid:
                        clean_sender = re.sub(
                            r"[^a-zA-Z0-9_\u0900-\u097F]",
                            "",
                            (handle or sender).strip(),
                        ).lower()
                        tid = f"user_{clean_sender}" if clean_sender else f"thread_{i}"

                    threads.append(
                        {
                            "thread_id": tid,
                            "sender": handle if handle else sender,
                            "display_name": display_name,
                            "handle": handle,
                            "users": [handle if handle else sender],
                            "last_message": snippet,
                            "sent_by_me": is_me,
                            "is_unread": is_unread,
                            "timestamp": None,
                            "url": "https://www.instagram.com/direct/inbox/",
                        }
                    )
                    if len(threads) >= amount:
                        break
            except Exception as exc:
                ig_log(f"Error parsing modern thread buttons: {exc}")

        return threads

    def get_thread_messages_action(
        self,
        ctx: Any,
        thread_id: str,
        sender_name: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """
        Opens a specific conversation/thread in the browser inbox,
        extracts all visible messages in the thread, determines direction (incoming vs outgoing),
        and returns them in chronological order.
        """
        if not self.is_browser_logged_in(ctx):
            raise InstagramSessionExpired("Instagram browser profile is not logged in.")

        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        try:
            for sel in [
                'button:has-text("Not Now")',
                'button:has-text("Cancel")',
                'button:has-text("Dismiss")',
                'div[role="dialog"] button',
            ]:
                for btn in page.query_selector_all(sel):
                    try:
                        btn.evaluate("el => el.click()")
                        page.wait_for_timeout(200)
                    except Exception:
                        pass
        except Exception:
            pass

        opened = False
        clean_tid = str(thread_id or "").strip()
        target_url = (
            f"https://www.instagram.com/direct/t/{clean_tid}/"
            if clean_tid and clean_tid.isdigit()
            else ""
        )

        cur_url = page.url or ""
        if clean_tid and f"/direct/t/{clean_tid}" in cur_url:
            opened = True

        if not opened and "/direct/" in cur_url:
            if clean_tid:
                cand_link = page.query_selector(f'a[href*="/direct/t/{clean_tid}"]')
                if cand_link:
                    try:
                        cand_link.evaluate("el => el.click()")
                        opened = True
                        page.wait_for_timeout(1500)
                    except Exception:
                        pass

            if not opened and sender_name:
                clean_target = sender_name.strip().lower()
                for btn in page.query_selector_all(
                    'div[role="button"], a[href*="/direct/t/"]'
                ):
                    raw_text = (btn.inner_text() or "").lower()
                    if clean_target in raw_text:
                        try:
                            btn.evaluate("el => el.click()")
                            opened = True
                            page.wait_for_timeout(1500)
                            break
                        except Exception:
                            pass

        if not opened:
            if target_url:
                page.goto(target_url, timeout=25000, wait_until="domcontentloaded")
                page.wait_for_timeout(2000)
                opened = True
            elif sender_name and re.match(r"^[a-zA-Z0-9._]+$", sender_name.strip()):
                try:
                    page.goto(
                        f"https://www.instagram.com/{sender_name.strip()}/",
                        timeout=25000,
                        wait_until="domcontentloaded",
                    )
                    page.wait_for_timeout(1500)
                    msg_btn = page.query_selector(
                        'div[role="button"]:has-text("Message"), button:has-text("Message")'
                    )
                    if msg_btn:
                        msg_btn.evaluate("el => el.click()")
                        page.wait_for_timeout(2000)
                        opened = True
                except Exception as exc:
                    ig_log(f"Profile navigation notice for @{sender_name}: {exc}")

        if not opened:
            ig_log(
                f"[Browser Worker] Notice: Could not open chat conversation for {sender_name or clean_tid}"
            )
            return []

        page.wait_for_timeout(1500)

        extract_js = r"""
        () => {
            const results = [];
            const editor = document.querySelector('div[data-lexical-editor="true"], div[contenteditable="true"][role="textbox"], textarea');
            const editorLeft = editor ? editor.getBoundingClientRect().left : 0;
            const minChatLeft = editorLeft > 100 ? (editorLeft - 100) : Math.max(340, window.innerWidth * 0.30);

            const isInsideChat = (el) => {
                if (!el) return false;
                if (el.closest('a[href*="/direct/t/"]')) return false;
                if (el.closest('div[aria-label*="Direct" i], div[aria-label*="Chats" i]')) return false;
                const rect = el.getBoundingClientRect();
                return rect.left >= minChatLeft && rect.width > 0 && rect.height > 0;
            };

            // 1. Check for standard Instagram message rows (role="row")
            const rows = Array.from(document.querySelectorAll('div[role="row"]')).filter(isInsideChat);
            if (rows.length > 0) {
                for (const row of rows) {
                    const textEl = row.querySelector('div[dir="auto"], span[dir="auto"]');
                    let text = textEl ? textEl.innerText.trim() : "";
                    
                    if (!text || text.toLowerCase().includes("attachment")) {
                        const reelLink = row.querySelector('a[href*="/reel/"]');
                        const postLink = row.querySelector('a[href*="/p/"]');
                        const storyLink = row.querySelector('a[href*="/stories/"]');

                        if (reelLink) {
                            const rawHref = reelLink.getAttribute('href') || '';
                            const fullUrl = rawHref.startsWith('http') ? rawHref.split('?')[0] : `https://www.instagram.com${rawHref}`.split('?')[0];
                            const header = row.querySelector('header span, span[dir="auto"], div[dir="auto"]');
                            const creator = header ? header.innerText.trim() : '';
                            text = creator && !creator.includes('[') && !creator.toLowerCase().includes('attachment') && creator.length < 35 
                                ? `[Instagram Reel by @${creator}: ${fullUrl}]` 
                                : `[Instagram Reel: ${fullUrl}]`;
                        } else if (postLink) {
                            const rawHref = postLink.getAttribute('href') || '';
                            const fullUrl = rawHref.startsWith('http') ? rawHref.split('?')[0] : `https://www.instagram.com${rawHref}`.split('?')[0];
                            text = `[Instagram Post: ${fullUrl}]`;
                        } else if (storyLink) {
                            text = "[Instagram Story share]";
                        } else if (!text) {
                            if (row.querySelector('img[alt*="photo" i], img[src*="cdninstagram"]')) {
                                text = "[Photo]";
                            } else if (row.querySelector('video')) {
                                text = "[Video]";
                            } else if (row.querySelector('audio, [aria-label*="voice" i], [aria-label*="audio" i]')) {
                                text = "[Voice message]";
                            }
                        }
                    }
                    if (!text || text.length > 5000) continue;
                    if (["Active now", "Search", "Details", "Seen", "Message...", "New message", "Replies", "Tap and hold to react"].includes(text)) continue;
                    if (/^\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?$/i.test(text)) continue;
                    if (/^\d+\+?\s+new messages?$/i.test(text)) continue;
                    if (/^\d+\s*[smhdwy]$/i.test(text)) continue;
                    if (/^\d+\s*(?:sec|min|hr|hour|day|week|month|year)s?(?:\s+ago)?$/i.test(text)) continue;
                    if (/^(?:active\s+.*|seen(?:\s+.*)?|sent(?:\s+.*)?|just\s+now|typing\.{0,3})$/i.test(text)) continue;
                    if (/^(?:yesterday|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday)$/i.test(text)) continue;

                    const style = window.getComputedStyle(row);
                    const rect = row.getBoundingClientRect();
                    const textRect = textEl ? textEl.getBoundingClientRect() : rect;

                    const isMe = (
                        style.justifyContent === 'flex-end' ||
                        style.alignItems === 'flex-end' ||
                        row.querySelector('div[style*="justify-content: flex-end"]') !== null ||
                        textRect.left > (window.innerWidth * 0.52)
                    );

                    results.push({
                        text: text,
                        sent_by_me: isMe
                    });
                }
            }

            // 2. Fallback: Query all text bubbles in the main conversation pane
            if (results.length === 0) {
                const mainArea = document.querySelector('div[role="main"]') || document.body;
                const bubbles = Array.from(mainArea.querySelectorAll('div[dir="auto"], span[dir="auto"]')).filter(isInsideChat);

                for (const b of bubbles) {
                    if (b.closest('div[contenteditable="true"]') || b.closest('div[data-lexical-editor="true"]')) continue;
                    if (b.closest('header') || b.closest('nav')) continue;

                    let text = b.innerText.trim();
                    if (!text || text.toLowerCase().includes("attachment")) {
                        const bParent = b.closest('div[role="row"]') || b.parentElement;
                        const reelLink = bParent ? bParent.querySelector('a[href*="/reel/"]') : null;
                        const postLink = bParent ? bParent.querySelector('a[href*="/p/"]') : null;
                        if (reelLink) {
                            const rawHref = reelLink.getAttribute('href') || '';
                            const fullUrl = rawHref.startsWith('http') ? rawHref.split('?')[0] : `https://www.instagram.com${rawHref}`.split('?')[0];
                            text = `[Instagram Reel: ${fullUrl}]`;
                        } else if (postLink) {
                            const rawHref = postLink.getAttribute('href') || '';
                            const fullUrl = rawHref.startsWith('http') ? rawHref.split('?')[0] : `https://www.instagram.com${rawHref}`.split('?')[0];
                            text = `[Instagram Post: ${fullUrl}]`;
                        }
                    }
                    if (!text || text.length > 5000) continue;
                    if (["Active now", "Search", "Details", "Seen", "Message...", "New message", "Replies", "Tap and hold to react"].includes(text)) continue;
                    if (/^\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?$/i.test(text)) continue;
                    if (/^\d+\+?\s+new messages?$/i.test(text)) continue;
                    if (/^\d+\s*[smhdwy]$/i.test(text)) continue;
                    if (/^\d+\s*(?:sec|min|hr|hour|day|week|month|year)s?(?:\s+ago)?$/i.test(text)) continue;
                    if (/^(?:active\s+.*|seen(?:\s+.*)?|sent(?:\s+.*)?|just\s+now|typing\.{0,3})$/i.test(text)) continue;
                    if (/^(?:yesterday|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday)$/i.test(text)) continue;

                    const bRect = b.getBoundingClientRect();
                    const parent = b.parentElement;
                    const pStyle = parent ? window.getComputedStyle(parent) : null;
                    const isMe = (
                        (pStyle && (pStyle.justifyContent === 'flex-end' || pStyle.alignItems === 'flex-end')) ||
                        bRect.left > (window.innerWidth * 0.52)
                    );

                    results.push({
                        text: text,
                        sent_by_me: isMe
                    });
                }
            }

            return results;
        }
        """

        try:
            raw_msgs = page.evaluate(extract_js) or []
            msgs: list[dict[str, Any]] = []
            base_ts = time.time() - len(raw_msgs)
            for idx, m in enumerate(raw_msgs[-limit:]):
                t = str(m.get("text", "")).strip()
                if not t:
                    continue
                if re.match(r"^\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?$", t, re.IGNORECASE):
                    continue
                if re.match(r"^\d+\+?\s+new messages?$", t, re.IGNORECASE):
                    continue
                if re.match(r"^\d+\s*[smhdwy]$", t, re.IGNORECASE):
                    continue
                if re.match(r"^\d+\s*(?:sec|min|hr|hour|day|week|month|year)s?(?:\s+ago)?$", t, re.IGNORECASE):
                    continue
                if re.match(r"^(?:active\s+.*|seen(?:\s+.*)?|sent(?:\s+.*)?|just\s+now|typing\.{0,3})$", t, re.IGNORECASE):
                    continue
                if re.match(r"^(?:yesterday|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday)$", t, re.IGNORECASE):
                    continue
                if t.lower() in (
                    "active now",
                    "search",
                    "details",
                    "seen",
                    "message...",
                    "new message",
                    "replies",
                    "tap and hold to react",
                ):
                    continue
                msgs.append(
                    {
                        "text": t,
                        "sent_by_me": bool(m.get("sent_by_me", False)),
                        "timestamp": base_ts + idx,
                        "sender": "me"
                        if m.get("sent_by_me")
                        else (sender_name or "Unknown"),
                    }
                )

            # Trigger read-receipt in Instagram Web by focusing the conversation container
            try:
                for target_sel in (
                    'div[data-lexical-editor="true"]',
                    'div[contenteditable="true"][role="textbox"]',
                    'div[role="main"]',
                ):
                    elem = page.query_selector(target_sel)
                    if elem:
                        elem.focus()
                        break
            except Exception:
                pass

            return msgs
        except Exception as exc:
            ig_log(f"Error extracting messages from thread {clean_tid}: {exc}")
            return []

    def send_dm_action(
        self,
        ctx: Any,
        recipient: str,
        message_text: str,
        open_in_browser: bool = True,
    ) -> dict[str, Any]:
        if not self.is_browser_logged_in(ctx):
            raise InstagramSessionExpired("Instagram browser profile is not logged in.")

        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        recipient = _resolve_instagram_alias(recipient)
        recipient = str(recipient).strip().lstrip("@")
        thread_id = recipient if recipient.isdigit() else ""

        if thread_id:
            target_url = f"https://www.instagram.com/direct/t/{thread_id}/"
            page.goto(target_url, timeout=30000, wait_until="domcontentloaded")
        else:
            found_thread = False

            if re.match(r"^[a-zA-Z0-9._]+$", recipient):
                try:
                    page.goto(
                        f"https://www.instagram.com/{recipient}/",
                        timeout=30000,
                        wait_until="domcontentloaded",
                    )
                    page.wait_for_timeout(2000)
                    cur_url = (page.url or "").lower()
                    if any(
                        k in cur_url
                        for k in (
                            "/accounts/login",
                            "two_step",
                            "two_factor",
                            "/challenge",
                        )
                    ):
                        raise InstagramSessionExpired(
                            f"Instagram session expired (redirected to {page.url})."
                        )

                    msg_btn = page.query_selector(
                        'div[role="button"]:has-text("Message"), button:has-text("Message")'
                    )
                    if msg_btn:
                        msg_btn.evaluate("el => el.click()")
                        page.wait_for_timeout(2500)
                        found_thread = True
                except InstagramSessionExpired:
                    raise
                except Exception as exc:
                    ig_log(
                        f"Direct profile message navigation notice for @{recipient}: {exc}"
                    )

            if not found_thread:
                if "/direct/inbox" not in page.url:
                    page.goto(
                        "https://www.instagram.com/direct/inbox/",
                        timeout=30000,
                        wait_until="domcontentloaded",
                    )
                page.wait_for_timeout(1500)

                cur_url = (page.url or "").lower()
                if any(
                    k in cur_url
                    for k in (
                        "/accounts/login",
                        "two_step",
                        "two_factor",
                        "/challenge",
                    )
                ):
                    raise InstagramSessionExpired(
                        f"Instagram session expired (redirected to {page.url})."
                    )

                try:
                    for sel in [
                        'button:has-text("Not Now")',
                        'button:has-text("Cancel")',
                        'div[role="dialog"] button',
                    ]:
                        for btn in page.query_selector_all(sel):
                            try:
                                btn.evaluate("el => el.click()")
                                page.wait_for_timeout(200)
                            except Exception:
                                pass
                except Exception:
                    pass

                clean_recip = re.sub(r"[^\w.]", "", recipient.lower()).strip()

                links = page.query_selector_all('a[href*="/direct/t/"]')
                for link in links:
                    raw_text = (link.inner_text() or "").lower()
                    clean_text = re.sub(r"[^\w.]", "", raw_text)
                    if (recipient.lower() in raw_text) or (
                        clean_recip and clean_recip in clean_text
                    ):
                        link.evaluate("el => el.click()")
                        found_thread = True
                        page.wait_for_timeout(2000)
                        break

                if not found_thread:
                    for btn in page.query_selector_all('div[role="button"]'):
                        raw_text = (btn.inner_text() or "").lower()
                        clean_text = re.sub(r"[^\w.]", "", raw_text)
                        if (recipient.lower() in raw_text) or (
                            clean_recip and clean_recip in clean_text
                        ):
                            btn.evaluate("el => el.click()")
                            found_thread = True
                            page.wait_for_timeout(2000)
                            break

                if not found_thread:
                    raise RuntimeError(
                        f"Could not find conversation for '{recipient}'. Check recent inbox threads or provide numeric thread ID."
                    )

        editor_loc = page.locator(
            'div[data-lexical-editor="true"], div[contenteditable="true"][role="textbox"], textarea'
        ).first
        try:
            editor_loc.wait_for(state="visible", timeout=15000)
        except Exception:
            raise RuntimeError("Could not find message input box on chat thread.")

        try:
            editor_loc.click(force=True)
            page.wait_for_timeout(300)
            try:
                editor_loc.fill(message_text)
            except Exception:
                editor_loc.press_sequentially(message_text, delay=20)
        except Exception as exc:
            ig_log(f"Error focusing/filling editor: {exc}")
            page.keyboard.type(message_text, delay=20)

        page.wait_for_timeout(500)

        send_btn = page.locator(
            'div[role="button"]:has-text("Send"), button:has-text("Send")'
        ).first
        if send_btn.count() > 0 and send_btn.is_visible():
            try:
                send_btn.click()
            except Exception:
                send_btn.evaluate("el => el.click()")
        else:
            editor_loc.press("Enter")

        page.wait_for_timeout(2000)

        cur_url = page.url
        tid_match = re.search(r"/direct/t/([^/]+)", cur_url)
        final_tid = tid_match.group(1) if tid_match else thread_id
        browser_url = (
            f"https://www.instagram.com/direct/t/{final_tid}/"
            if final_tid
            else cur_url
        )

        if open_in_browser:
            try:
                webbrowser.open(browser_url)
            except Exception as exc:
                ig_log(f"Browser launch notice: {exc}")

        try:
            # from decision.timeline_tracker import record_message
            # record_message(
            #     platform="instagram",
            #     sender="Boss",
            #     recipient=recipient,
            #     content=message_text,
            #     direction="outgoing",
            #     metadata={"thread_id": final_tid, "url": browser_url},
            # )
            pass
        except Exception:
            pass

        try:
            record_insta_message(
                sender="me",
                recipient=recipient,
                content=message_text,
                thread_id=final_tid,
                direction="outgoing",
                is_unread=False,
                timestamp=time.time(),
                metadata={"url": browser_url},
            )
        except Exception as idb_err:
            ig_log(f"InstaDB outgoing DM record notice: {idb_err}")

        try:
            from mgc.chat import ingest_chat_turn
            ingest_chat_turn(
                platform="instagram",
                sender="Boss",
                recipient=recipient,
                content=message_text,
                direction="outgoing",
                channel_id=final_tid,
                metadata={"url": browser_url, "provenance": 3},
            )
        except Exception as mgc_err:
            ig_log(f"MGC outgoing DM sync notice: {mgc_err}")

        return {
            "status": "success",
            "recipient": recipient,
            "thread_id": final_tid,
            "message": message_text,
            "browser_url": browser_url,
        }

    def _poll_inbox(self, ctx: Any) -> None:
        """
        Polls the Instagram Direct inbox for new incoming messages.
        Deduplicates against `insta.db`, extracts full thread message history when a snippet changes,
        seeds baseline silently on startup, and dispatches voice/HUD notifications for new messages.
        """
        try:
            known_hashes = get_known_insta_message_hashes()
        except Exception as db_init_err:
            ig_log(f"[Browser Worker] Warning loading insta.db hashes: {db_init_err}")
            known_hashes = set()

        is_baseline_run = not getattr(self, "_has_initialized_baseline", False)
        threads = self.get_inbox_action(ctx, amount=10)

        for thread in threads:
            sender = thread.get("sender", "Unknown").strip()
            handle = thread.get("handle") or sender
            clean_sender = re.sub(
                r"[^a-zA-Z0-9_\u0900-\u097F]", "", handle
            ).lower()
            tid = thread.get("thread_id")
            if not tid:
                tid = f"user_{clean_sender}" if clean_sender else "unknown_thread"

            last_msg = thread.get("last_message", "").strip()
            is_me = thread.get("sent_by_me", False)
            is_unread = thread.get("is_unread", False)
            seen_sigs = self._thread_seen_signatures.setdefault(tid, set())

            if not last_msg:
                continue

            last_w_id, last_w_ts = get_thread_watermark(tid)

            if is_me:
                seen_sigs.add(last_msg)
                self._last_processed_msgs[tid] = last_msg
                set_thread_watermark(tid, last_msg, time.time())
                continue

            # If watermark already matches this last message snippet and thread is not unread, skip inspection
            if (
                last_w_id
                and last_w_id == last_msg
                and not is_unread
                and not is_baseline_run
            ):
                continue

            thread_sig = f"{tid}:{last_msg}"
            needs_inspect = is_baseline_run or (thread_sig not in seen_sigs)
            if not needs_inspect:
                continue

            ig_log(
                f"[Browser Worker] Inspecting conversation with @{sender} (thread_id: {tid}, unread: {is_unread}, snippet: '{last_msg[:30]}')..."
            )

            thread_messages = self.get_thread_messages_action(
                ctx,
                thread_id=tid,
                sender_name=handle or sender,
                limit=35,
            )

            new_incoming_messages: list[str] = []
            messages_to_record: list[dict[str, Any]] = []

            seen_sigs.add(thread_sig)
            seen_sigs.add(last_msg)

            if thread_messages:
                for m in thread_messages:
                    m_text = (m.get("text") or "").strip()
                    if not m_text:
                        continue
                    seen_sigs.add(m_text)

                    m_sent_by_me = bool(m.get("sent_by_me", False))
                    m_sender = "me" if m_sent_by_me else (handle or sender)
                    m_dir = "outgoing" if m_sent_by_me else "incoming"

                    keys_to_check = normalize_msg_keys(m_sender, m_text, thread_id=tid)
                    is_known = any(k in known_hashes for k in keys_to_check)

                    if not is_known:
                        messages_to_record.append(
                            {
                                "sender": m_sender,
                                "recipient": "me"
                                if not m_sent_by_me
                                else (handle or sender),
                                "content": m_text,
                                "thread_id": tid,
                                "direction": m_dir,
                                "is_unread": is_unread if not m_sent_by_me else False,
                                "timestamp": m.get("timestamp") or time.time(),
                                "metadata": {
                                    "thread_id": tid,
                                    "source": "browser_worker_inspect",
                                },
                            }
                        )
                        known_hashes.update(keys_to_check)
                        if not m_sent_by_me:
                            new_incoming_messages.append(m_text)
            else:
                keys_to_check = normalize_msg_keys(
                    handle or sender, last_msg, thread_id=tid
                )
                is_known = any(k in known_hashes for k in keys_to_check)
                if not is_known and not is_me:
                    messages_to_record.append(
                        {
                            "sender": handle or sender,
                            "recipient": "me",
                            "content": last_msg,
                            "thread_id": tid,
                            "direction": "incoming",
                            "is_unread": is_unread,
                            "timestamp": time.time(),
                            "metadata": {
                                "thread_id": tid,
                                "source": "browser_worker_snippet_fallback",
                            },
                        }
                    )
                    known_hashes.update(keys_to_check)
                    new_incoming_messages.append(last_msg)

            if messages_to_record:
                try:
                    record_messages_batch(messages_to_record)
                    ig_log(
                        f"[Browser Worker] Stored {len(messages_to_record)} new messages into insta.db for @{sender}."
                    )
                except Exception as b_err:
                    ig_log(f"[Browser Worker] Batch save error in insta.db: {b_err}")

            set_thread_watermark(tid, last_msg, time.time())
            self._last_processed_msgs[tid] = last_msg

            is_cold_thread = last_w_id is None and last_w_ts == 0.0
            if is_baseline_run and is_cold_thread:
                ig_log(
                    f"[Browser Worker] Baseline seeded for @{sender} ({len(messages_to_record)} msgs). No old notification sent."
                )
                continue

            if new_incoming_messages:
                num_new = len(new_incoming_messages)
                latest_content = new_incoming_messages[-1]
                ig_log(
                    f"[Browser Worker] Alerting {num_new} fresh DM(s) from @{sender}: {latest_content[:60]}"
                )

                snippet_lower = (last_msg or "").lower()
                is_attachment_snippet = any(
                    tok in snippet_lower
                    for tok in (
                        "sent an attachment",
                        "sent a reel",
                        "sent a post",
                        "sent a photo",
                        "sent a video",
                    )
                )
                for msg_txt in new_incoming_messages:
                    try:
                        # Skip bare creator names/handles scraped from shared reels/attachments
                        if is_attachment_snippet:
                            import unicodedata as _ud

                            norm_txt = _ud.normalize("NFKC", msg_txt).strip()
                            words = norm_txt.split()
                            if len(words) <= 2 and not any(ch in norm_txt for ch in ("?", "!", ".", ",")):
                                continue
                        from mgc.chat import ingest_chat_turn
                        ingest_chat_turn(
                            platform="instagram",
                            sender=handle or sender,
                            content=msg_txt,
                            direction="incoming",
                            recipient="Boss",
                            channel_id=tid,
                        )
                    except Exception:
                        pass

                if self.service._reply_callback:
                    is_auto = tid in self.service._auto_threads
                    ai_resp = self.service._reply_callback(
                        tid, handle or sender, latest_content, is_auto
                    )
                    if ai_resp:
                        ig_log(
                            f"Auto-replying via browser to @{sender}: {ai_resp[:40]}..."
                        )
                        self.send_dm_action(
                            ctx, tid, ai_resp, open_in_browser=True
                        )
                else:
                    try:
                        clean_name = (handle or sender).strip()
                        if num_new == 1:
                            if "[Instagram Reel" in latest_content:
                                spoken = f"You received an Instagram Reel from {clean_name}."
                                card_msg = f"🎬 Instagram Reel from @{clean_name}:\n{latest_content}"
                            elif "[Instagram Post" in latest_content:
                                spoken = f"You received an Instagram Post from {clean_name}."
                                card_msg = f"📷 Instagram Post from @{clean_name}:\n{latest_content}"
                            elif "[Voice" in latest_content or "[Audio" in latest_content:
                                spoken = f"You received a voice message from {clean_name}."
                                card_msg = f"🎤 Voice message from @{clean_name}."
                            else:
                                spoken = f"You received an Instagram message from {clean_name}: {latest_content[:60]}"
                                card_msg = f"💬 Instagram DM from @{clean_name}:\n{latest_content}"
                        else:
                            spoken = f"You received {num_new} new Instagram messages from {clean_name}. Latest: {latest_content[:60]}"
                            bullets = "\n".join(
                                f"• {m[:100]}" for m in new_incoming_messages[-5:]
                            )
                            card_msg = f"💬 {num_new} new Instagram DMs from @{clean_name}:\n{bullets}"

                        speak_native(
                            text=spoken,
                            sender=f"@{clean_name} (Instagram)",
                            message=card_msg,
                            extra={
                                "source": "instagram_dm",
                                "sender": clean_name,
                                "thread_id": tid,
                                "new_messages_count": num_new,
                                "timestamp": time.time(),
                            },
                        )
                    except Exception as exc:
                        ig_log(f"Voice alert error: {exc}")

        if is_baseline_run:
            self._has_initialized_baseline = True
            ig_log(
                "[Browser Worker] Inbox baseline initialization complete. Active listener ready."
            )
