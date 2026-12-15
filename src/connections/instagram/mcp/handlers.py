"""
connections/instagram/mcp/handlers.py
═══════════════════════════════════════════════════════════════════════════════
Luna tool action dispatcher for Instagram actions and auto-discovery manifest.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..config import _resolve_instagram_alias, ig_log
from ..database import get_insta_db
from ..service import InstagramService
from .schemas import TOOL_SPEC


def instagram_action(
    parameters: dict[str, Any] | None = None,
    player: Any = None,
    speak: Callable[[str], Any] | None = None,
    response: Any = None,
    session_memory: Any = None,
) -> str:
    """
    Unified entry point for Instagram MCP tool calls in Luna.
    Supports reading inbox, sending DMs, publishing photos/reels, profile lookup,
    story monitoring, alias management, database queries, and daemon control.
    """
    p = parameters or {}
    action = str(p.get("action", "get_inbox")).lower().strip()
    svc = InstagramService.instance()

    try:
        non_auth_actions = {
            "start_daemon",
            "stop_daemon",
            "set_alias",
            "add_alias",
            "create_alias",
            "remove_alias",
            "delete_alias",
            "unalias",
            "list_aliases",
            "aliases",
            "get_aliases",
            "watched_stories",
            "list_story_watches",
            "story_watches",
            "story_users",
            "search_messages",
            "db_messages",
            "db_stories",
        }
        if (
            action not in non_auth_actions
            and action not in ("login", "connect", "browser_login")
            and not svc.is_authenticated()
        ):
            ig_log(
                f"Action '{action}' requested while Instagram is not authenticated. Returning not authenticated."
            )
            return "Instagram is not authenticated. Please ask me to log in to Instagram if you want to connect your account."

        if action in (
            "get_inbox",
            "inbox",
            "check_messages",
            "read_dms",
            "get_messages",
            "read_messages",
            "read_thread",
            "thread_messages",
        ):
            target_recip = p.get("recipient") or p.get("username") or p.get("to")
            limit = int(p.get("limit", 10 if target_recip else 5))

            if target_recip:
                clean_target = _resolve_instagram_alias(str(target_recip))
                res = svc.get_thread_messages(clean_target, amount=limit)
                msgs = res.get("messages", [])
                uname = res.get("username") or clean_target
                dname = res.get("display_name")
                tid = res.get("thread_id")

                label = f"@{uname}"
                if dname and dname.lower() != uname.lower():
                    label += f" ({dname})"
                if tid:
                    label += f" [Thread: {tid}]"

                if not msgs:
                    return f"No recent messages found with {label}."

                lines = [f"Conversation with {label} ({len(msgs)} message(s)):"]
                for m in msgs:
                    ts_str = (
                        f" [{m.get('timestamp')[:16]}]"
                        if m.get("timestamp")
                        else ""
                    )
                    if m.get("sent_by_me"):
                        lines.append(f"-{ts_str} You: \"{m.get('text')}\"")
                    else:
                        lines.append(f"-{ts_str} {label}: \"{m.get('text')}\"")
                msg = "\n".join(lines)
                if speak:
                    speak(f"Here are the recent messages with {uname}.")
                return msg

            threads = svc.get_inbox(amount=limit)
            if not threads:
                return "Your Instagram inbox has no recent messages or conversations."
            lines = [f"Found {len(threads)} recent conversation(s):"]
            for t in threads:
                handle = t.get("handle") or t.get("sender") or "Unknown"
                dname = t.get("display_name")
                tid = t.get("thread_id")
                last = t.get("last_message", "")

                user_label = f"@{handle}"
                if dname and dname.lower() != handle.lower():
                    user_label += f" ({dname})"
                if tid:
                    user_label += f" [Thread: {tid}]"

                if t.get("sent_by_me"):
                    lines.append(f"- You replied to {user_label}: \"{last}\"")
                else:
                    lines.append(f"- {user_label}: \"{last}\"")
            msg = "\n".join(lines)
            if speak:
                speak(f"You have {len(threads)} recent Instagram conversations.")
            return msg

        elif action in ("send_dm", "send", "message", "reply"):
            recipient = p.get("recipient") or p.get("username") or p.get("to")
            msg_text = p.get("message") or p.get("text") or p.get("content")
            if not recipient or not msg_text:
                return "Please provide both 'recipient' (username, alias, or thread ID) and 'message' to send."
            recipient = _resolve_instagram_alias(str(recipient))
            open_browser = bool(p.get("open_in_browser", True))
            res = svc.send_dm(
                recipient, str(msg_text), open_in_browser=open_browser
            )
            recip_clean = res.get("recipient", recipient)
            out = (
                f"Instagram DM successfully sent to @{recip_clean}: \"{msg_text}\". "
                f"Opened in browser: {res.get('browser_url', '')}"
            )
            if speak:
                speak(f"Message sent to {recip_clean} on Instagram.")
            return out

        elif action in ("post_photo", "photo", "upload_photo", "post_image"):
            image_path = p.get("image_path") or p.get("file_path") or p.get("path")
            if not image_path:
                return "Please provide 'image_path' to the photo file you want to publish."
            caption = str(p.get("caption", ""))
            open_browser = bool(p.get("open_in_browser", True))
            res = svc.post_photo(
                str(image_path), caption=caption, open_in_browser=open_browser
            )
            out = f"Photo successfully published to Instagram! Post URL: {res.get('post_url')}"
            if speak:
                speak("Your photo has been published to Instagram.")
            return out

        elif action in ("post_reel", "reel", "post_video", "upload_reel"):
            video_path = p.get("video_path") or p.get("file_path") or p.get("path")
            if not video_path:
                return "Please provide 'video_path' to the video file you want to publish."
            caption = str(p.get("caption", ""))
            thumb = p.get("thumbnail_path")
            open_browser = bool(p.get("open_in_browser", True))
            res = svc.post_reel(
                str(video_path),
                caption=caption,
                thumbnail_path=str(thumb) if thumb else None,
                open_in_browser=open_browser,
            )
            out = f"Reel successfully published to Instagram! Reel URL: {res.get('reel_url')}"
            if speak:
                speak("Your Reel has been published to Instagram.")
            return out

        elif action in ("get_user_info", "user_info", "profile", "user_profile"):
            uname = p.get("username") or p.get("recipient")
            if not uname:
                return "Please provide 'username' to inspect."
            u = svc.get_user_profile(str(uname))
            return (
                f"Instagram Profile @{u.get('username')}:\n"
                f"- Name: {u.get('full_name')}\n"
                f"- Bio: {u.get('bio')}\n"
                f"- Followers: {u.get('followers'):,}\n"
                f"- Following: {u.get('following'):,}\n"
                f"- Posts: {u.get('posts_count')}\n"
                f"- Verified: {'Yes' if u.get('is_verified') else 'No'}\n"
                f"- URL: {u.get('url')}"
            )

        elif action in ("start_daemon", "start_listener", "start_polling"):
            svc.start_daemon()
            return "Instagram background message monitoring daemon started."

        elif action in ("stop_daemon", "stop_listener", "stop_polling"):
            svc.stop_daemon()
            return "Instagram background message monitoring daemon stopped."

        elif action in (
            "watch_story",
            "add_story_watch",
            "allow_story_user",
            "watch_user",
        ):
            uname = p.get("username") or p.get("recipient") or p.get("user")
            if not uname:
                return "Please provide 'username' to watch (e.g. '@xyz')."
            res_str = svc.add_watched_story_user(str(uname))
            if speak:
                speak(f"Added {uname} to your Instagram story watch list.")
            return res_str

        elif action in (
            "unwatch_story",
            "remove_story_watch",
            "disallow_story_user",
            "unwatch_user",
        ):
            uname = p.get("username") or p.get("recipient") or p.get("user")
            if not uname:
                return "Please provide 'username' to unwatch."
            res_str = svc.remove_watched_story_user(str(uname))
            if speak:
                speak(f"Removed {uname} from your Instagram story watch list.")
            return res_str

        elif action in (
            "watched_stories",
            "list_story_watches",
            "story_watches",
            "story_users",
        ):
            return svc.list_watched_story_users()

        elif action in ("check_stories", "check_story"):
            found = svc.check_watched_stories(announce=True)
            if found:
                names = ", ".join(f"@{s['username']}" for s in found)
                msg = f"New story detected from: {names}!"
                if speak:
                    speak(msg)
                return msg
            watched = svc.load_watched_story_users()
            if not watched:
                return "No allowed users configured for story monitoring. Add users using action: 'watch_story'."
            return f"Checked stories for {len(watched)} watched user(s). No new stories detected."

        elif action in ("set_alias", "add_alias", "create_alias"):
            alias = p.get("alias") or p.get("name") or p.get("key")
            username = (
                p.get("username")
                or p.get("recipient")
                or p.get("handle")
                or p.get("user")
            )
            res_str = svc.set_alias(str(alias or ""), str(username or ""))
            if speak:
                speak(res_str)
            return res_str

        elif action in ("remove_alias", "delete_alias", "unalias"):
            alias = p.get("alias") or p.get("name") or p.get("key")
            res_str = svc.remove_alias(str(alias or ""))
            if speak:
                speak(res_str)
            return res_str

        elif action in ("list_aliases", "aliases", "get_aliases"):
            res_str = svc.list_aliases()
            if speak:
                speak("Here are your configured Instagram aliases.")
            return res_str

        elif action in ("search_messages", "db_messages"):
            query_str = str(p.get("message") or p.get("query") or "").strip()
            limit = int(p.get("limit", 20))
            raw_sender = p.get("username") or p.get("recipient")
            clean_sender = (
                _resolve_instagram_alias(str(raw_sender)) if raw_sender else None
            )
            db = get_insta_db()
            rows = (
                db.search_messages(query_str, limit=limit)
                if query_str
                else db.get_recent_messages(
                    limit=limit,
                    sender=clean_sender,
                )
            )
            if not rows:
                return "No matching Instagram messages found in insta.db."
            lines = [f"Found {len(rows)} message(s) in insta.db:"]
            for r in rows:
                lines.append(
                    f"- [{r.get('created_at', '')[:19]}] @{r.get('sender')} -> {r.get('recipient')}: \"{r.get('content')}\""
                )
            return "\n".join(lines)

        elif action in ("db_stories",):
            limit = int(p.get("limit", 20))
            rows = get_insta_db().get_recent_stories(
                limit=limit, username=p.get("username") or p.get("recipient")
            )
            if not rows:
                return "No recorded stories found in insta.db."
            lines = [f"Found {len(rows)} recorded story event(s) in insta.db:"]
            for r in rows:
                lines.append(
                    f"- [{r.get('created_at', '')[:19]}] @{r.get('username')}: {r.get('story_url')}"
                )
            return "\n".join(lines)

        elif action in ("login", "connect", "browser_login"):
            force = bool(p.get("force") or p.get("force_relogin"))
            if not force and svc.is_authenticated():
                u, _ = svc.load_credentials()
                svc.get_browser_worker()
                ig_log(
                    f"[Auth Engine] Instagram is already logged in and valid (@{u or 'user'}). Skipping login popup."
                )
                msg = f"Instagram is already logged in and valid as @{u or 'user'}."
                if speak:
                    speak(f"Instagram is already logged in and valid as {u or 'user'}.")
                return msg

            success = svc.ensure_authenticated(force_relogin=force)
            u, _ = svc.load_credentials()
            if success:
                msg = f"Instagram automated login completed successfully! Account @{u or 'user'} is authenticated and active."
                if speak:
                    speak(f"Instagram successfully logged in as {u or 'user'}.")
                return msg
            return "Instagram login automation completed, but session verification could not be confirmed. Please check credentials in config/insta.json."

        else:
            return (
                f"Unknown Instagram action: '{action}'. Available actions: "
                "get_inbox, get_messages, send_dm, post_photo, post_reel, get_user_info, "
                "watch_story, unwatch_story, watched_stories, check_stories, "
                "set_alias, remove_alias, list_aliases, search_messages, db_stories, "
                "start_daemon, stop_daemon, login."
            )

    except Exception as exc:
        err_msg = str(exc).lower()
        if any(
            k in err_msg
            for k in (
                "not logged in",
                "not authenticated",
                "session expired",
                "login_required",
                "checkpoint",
                "challenge",
                "rejected credentials",
                "profile is not logged in",
                "requires authentication",
                "unauthorized",
            )
        ):
            svc.mark_session_expired(str(exc))
            ig_log(
                f"Instagram action '{action}' blocked: not authenticated ({exc})."
            )
            return "Instagram is not authenticated (session expired or login required). Please ask me to log in to Instagram if you want to reconnect."
        ig_log(f"Instagram action '{action}' error: {exc}")
        return f"Instagram action '{action}' failed: {exc}"


# Alias for tool execution
instagram_mcp = instagram_action

# Tool declaration for Luna action discovery
TOOL: dict[str, Any] = {
    **TOOL_SPEC,
    "handler": instagram_action,
}
