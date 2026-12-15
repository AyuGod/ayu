"""
connections/instagram/auth/login.py
═══════════════════════════════════════════════════════════════════════════════
Autonomous Playwright browser login flow with credential auto-typing,
TOTP / WhatsApp 2FA handling, Gemini Vision CAPTCHA solving, and session capture.
"""

from __future__ import annotations

import random
import threading
import time
from typing import Any

from ..browser.launcher import launch_instagram_browser_context
from ..config import (
    BROWSER_PROFILE_DIR,
    CACHE_INS_DIR,
    ig_log,
    load_unified_config,
    save_unified_config,
)
from ..utils import clear_browser_profile_cache, kill_browser_processes, speak_native
from .captcha import solve_text_captcha_with_gemini
from .totp import generate_totp_code
from .two_factor import fetch_hermes_whatsapp_2fa_code

_auth_lock = threading.RLock()
_login_active: bool = False
_login_completed_event = threading.Event()


def _human_type(element: Any, text: str) -> None:
    """
    Types text into a Playwright/Camoufox input element with human-like cadence,
    then verifies `input_value()` matches `text` (falling back to `fill()` if
    special characters like '@' or React label re-renders scrambled the input).
    """
    try:
        element.click()
    except Exception:
        pass
    time.sleep(random.uniform(0.15, 0.28))

    try:
        element.fill("")
    except Exception:
        pass

    try:
        element.press_sequentially(text, delay=random.randint(60, 125))
    except Exception:
        try:
            element.type(text, delay=random.randint(60, 125))
        except Exception:
            element.fill(text)
            return

    # Verify the controlled React input actually received the exact string
    try:
        actual = element.input_value()
    except Exception:
        actual = text

    if actual != text:
        ig_log(
            f"Input value mismatch after sequential typing (len {len(actual)} vs {len(text)}); "
            "falling back to atomic fill()."
        )
        try:
            element.fill("")
            element.fill(text)
        except Exception:
            pass


def _launch_browser_login_impl(headless: bool = False) -> bool:
    """
    Launches Chromium browser for Instagram login with intelligent auto-fill for password
    and TOTP/WhatsApp 2FA, persisting captured session credentials into `config/insta.json`.
    """
    kill_browser_processes()
    ig_log("Launching Chromium browser for Instagram login...")
    from playwright.sync_api import sync_playwright

    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    login_start_time = time.time()

    cfg = load_unified_config()
    username = str(cfg.get("instagram_username", "")).strip()
    if username.startswith("YOUR_"):
        username = ""

    phone_number = str(
        cfg.get("instagram_phone_number", "")
        or cfg.get("phone", "")
        or cfg.get("number", "")
    ).strip()
    if phone_number.startswith("YOUR_"):
        phone_number = ""

    email = str(
        cfg.get("instagram_email", "") or cfg.get("email", "")
    ).strip()
    if email.startswith("YOUR_"):
        email = ""

    candidate_identifiers: list[tuple[str, str]] = []
    if username:
        candidate_identifiers.append(("username", username))
    if phone_number:
        candidate_identifiers.append(("phone number", phone_number))
    if email:
        candidate_identifiers.append(("email", email))

    current_identifier_index = 0
    last_retry_time = 0.0
    cache_cleared_retry = False

    raw_password = str(cfg.get("instagram_account_password", "")).strip()
    if raw_password.startswith("YOUR_"):
        raw_password = ""
    if not raw_password:
        p_val = str(cfg.get("instagram_password", "")).strip()
        if (
            p_val
            and not p_val.startswith("sessionid:")
            and not p_val.startswith("YOUR_")
        ):
            raw_password = p_val

    totp_secret = str(cfg.get("instagram_totp_secret", "")).strip()
    if totp_secret.startswith("YOUR_"):
        totp_secret = ""

    with sync_playwright() as p:
        ctx = launch_instagram_browser_context(
            p,
            BROWSER_PROFILE_DIR,
            headless=headless,
            no_viewport=True,
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.instagram.com/accounts/login/", timeout=60000)
        try:
            page.bring_to_front()
        except Exception:
            pass
        ig_log("Opened Instagram login page. Monitoring for login and 2FA...")

        password_typed = False
        totp_typed = False
        two_fa_spoken = False
        captcha_spoken = False
        logged_in = False
        detected_username = username
        whatsapp_first_detected_time: float | None = None

        for step in range(300):
            try:
                cur_url = page.url.lower()

                if step % 5 == 0:
                    try:
                        page.screenshot(
                            path=str(CACHE_INS_DIR / "ig_current_state.png")
                        )
                        ig_log(f"[Browser Heartbeat {step}] URL: {page.url}")
                    except Exception:
                        pass

                if "captcha" in cur_url and not captcha_spoken:
                    speak_native(
                        "Instagram security check detected. Please enter the captcha in the browser window."
                    )
                    ig_log("Instagram security captcha challenge detected.")
                    captcha_spoken = True

                # 1. Check if already logged in
                cookies = ctx.cookies("https://www.instagram.com")
                cmap = {c["name"]: c["value"] for c in cookies}
                is_auth_page = any(
                    x in cur_url
                    for x in ["/accounts/login", "two_step", "two_factor", "/challenge"]
                )
                has_feed_elem = False
                try:
                    feed_elem = page.query_selector(
                        'svg[aria-label="Direct"], svg[aria-label="Messages"], svg[aria-label="Home"], a[href="/"]'
                    )
                    has_feed_elem = feed_elem is not None and feed_elem.is_visible()
                except Exception:
                    pass

                if (
                    "sessionid" in cmap
                    and "ds_user_id" in cmap
                    and (not is_auth_page or has_feed_elem)
                ):
                    logged_in = True
                    sid = cmap["sessionid"]
                    uid = cmap["ds_user_id"]
                    time.sleep(2)
                    try:
                        u = page.evaluate(
                            "() => window._sharedData?.config?.viewer?.username || ''"
                        )
                        if u:
                            detected_username = u
                        else:
                            parts = [
                                x
                                for x in page.url.replace(
                                    "https://www.instagram.com/", ""
                                ).split("/")
                                if x
                            ]
                            if parts and parts[0] not in [
                                "accounts",
                                "direct",
                                "explore",
                                "reels",
                            ]:
                                detected_username = parts[0]
                    except Exception:
                        pass

                    updates: dict[str, Any] = {
                        "instagram_sessionid": sid,
                        "instagram_user_id": uid,
                        "instagram_password": f"sessionid:{sid}",
                        "instagram_browser_authenticated": True,
                    }
                    if detected_username:
                        updates["instagram_username"] = detected_username
                    if raw_password:
                        updates["instagram_account_password"] = raw_password

                    save_unified_config(updates)
                    ig_log(
                        f"[SUCCESS] Instagram connected as @{detected_username or 'user'}!"
                    )
                    speak_native(
                        f"Instagram successfully authenticated as {detected_username or 'user'}."
                    )
                    break

                # 2. Check for Account Tile / "Continue as @username" button
                if not password_typed:
                    try:
                        cont_btn = page.query_selector(
                            'button:has-text("Continue as"), button:has-text("Continue"), div[role="button"]:has-text("Continue")'
                        )
                        if cont_btn and cont_btn.is_visible():
                            pwd_test = page.query_selector(
                                'input[type="password"], input[name="password"]'
                            )
                            if not pwd_test or not pwd_test.is_visible():
                                cont_btn.click()
                                ig_log("Clicked 'Continue' profile button.")
                                page.wait_for_timeout(1000)
                    except Exception:
                        pass

                # 3. Auto-type username and password if inputs are visible
                #    Instagram now uses a two-step flow:
                #      Step A — username field visible, no password field yet → fill username, click Next
                #      Step B — password field appears → fill password, click Log in
                if raw_password and not password_typed:
                    # ── Step A: fill identifier when input field is present ──────────
                    user_input = page.query_selector(
                        'input[name="email"], input[name="username"], '
                        'input[autocomplete*="username"], input[type="text"]'
                    )
                    pwd_input = page.query_selector(
                        'input[name="pass"], input[name="password"], input[type="password"]'
                    )

                    # Determine active candidate identifier (username -> phone -> email)
                    active_id_type = "username"
                    active_id_val = username
                    if candidate_identifiers:
                        active_id_type, active_id_val = candidate_identifiers[current_identifier_index]

                    # Fill identifier if visible and empty
                    if user_input and user_input.is_visible():
                        cur_u = ""
                        try:
                            cur_u = user_input.input_value()
                        except Exception:
                            pass
                        if not cur_u and active_id_val:
                            _human_type(user_input, active_id_val)
                            ig_log(f"Auto-typed Instagram {active_id_type}.")
                            page.wait_for_timeout(random.randint(300, 600))

                        # If no password field yet, press Enter/Next to advance to step B
                        if not pwd_input or not pwd_input.is_visible():
                            try:
                                user_input.press("Enter")
                                ig_log(f"Pressed Enter on {active_id_type} field to advance to password step.")
                            except Exception:
                                pass
                            page.wait_for_timeout(1500)
                            # Re-query password after page transition
                            pwd_input = page.query_selector(
                                'input[name="password"], input[name="pass"], input[type="password"]'
                            )

                    # ── Step B: fill password when password field is now visible ──────────
                    if pwd_input and pwd_input.is_visible():
                        _human_type(pwd_input, raw_password)
                        page.wait_for_timeout(random.randint(400, 800))

                        submitted = False
                        login_btn = page.query_selector(
                            'div[role="button"]:has-text("Log in"), '
                            'button[type="submit"], '
                            'div[role="button"]:has-text("Log In"), '
                            'button:has-text("Log in")'
                        )
                        if login_btn and login_btn.is_visible():
                            try:
                                login_btn.hover()
                                page.wait_for_timeout(random.randint(150, 300))
                                login_btn.click()
                                submitted = True
                            except Exception:
                                try:
                                    login_btn.evaluate("el => el.click()")
                                    submitted = True
                                except Exception:
                                    pass
                        if not submitted:
                            try:
                                pwd_input.press("Enter")
                            except Exception:
                                pass

                        password_typed = True
                        last_retry_time = time.time()
                        ig_log(
                            f"Auto-typed Instagram {active_id_type} and credentials, and submitted login form."
                        )
                        page.wait_for_timeout(3500)
                        try:
                            page.screenshot(
                                path=str(CACHE_INS_DIR / "ig_live_login.png")
                            )
                        except Exception:
                            pass
                        ig_log(f"Post-submit URL: {page.url}")

                try:
                    err_alert = page.query_selector(
                        'p[role="alert"], div[role="alert"], span:has-text("incorrect"), span:has-text("Sorry")'
                    )
                    if err_alert and err_alert.is_visible():
                        err_text = (err_alert.inner_text() or "").strip()
                        if err_text:
                            ig_log(f"Instagram login page alert: {err_text}")
                            if (
                                password_typed
                                and (current_identifier_index + 1) < len(candidate_identifiers)
                                and (time.time() - last_retry_time) > 4.0
                            ):
                                current_identifier_index += 1
                                next_type, next_val = candidate_identifiers[current_identifier_index]
                                last_retry_time = time.time()
                                ig_log(
                                    f"Login failed with previous credentials. Falling back to {next_type}."
                                )
                                speak_native(
                                    f"Instagram login rejected previous credentials. Retrying with {next_type}..."
                                )
                                user_input = page.query_selector(
                                    'input[name="email"], input[name="username"], '
                                    'input[autocomplete*="username"], input[type="text"]'
                                )
                                if user_input and user_input.is_visible():
                                    user_input.click()
                                    page.keyboard.press("Control+A")
                                    page.keyboard.press("Backspace")
                                    page.wait_for_timeout(random.randint(150, 300))
                                    _human_type(user_input, next_val)
                                    page.wait_for_timeout(random.randint(250, 500))

                                pwd_input = page.query_selector(
                                    'input[name="pass"], input[name="password"], input[type="password"]'
                                )
                                if pwd_input and pwd_input.is_visible():
                                    pwd_input.click()
                                    page.keyboard.press("Control+A")
                                    page.keyboard.press("Backspace")
                                    page.wait_for_timeout(random.randint(150, 300))
                                    _human_type(pwd_input, raw_password)
                                    page.wait_for_timeout(random.randint(350, 650))

                                    submitted = False
                                    login_btn = page.query_selector(
                                        'div[role="button"]:has-text("Log in"), '
                                        'button[type="submit"], '
                                        'div[role="button"]:has-text("Log In"), '
                                        'button:has-text("Log in")'
                                    )
                                    if login_btn and login_btn.is_visible():
                                        try:
                                            login_btn.hover()
                                            page.wait_for_timeout(random.randint(150, 280))
                                            login_btn.click()
                                            submitted = True
                                        except Exception:
                                            try:
                                                login_btn.evaluate("el => el.click()")
                                                submitted = True
                                            except Exception:
                                                pass
                                    if not submitted:
                                        try:
                                            pwd_input.press("Enter")
                                        except Exception:
                                            pass

                                    ig_log(
                                        f"Submitted Instagram login form using {next_type}: {next_val}"
                                    )
                                    page.wait_for_timeout(3500)
                            elif (
                                password_typed
                                and not cache_cleared_retry
                                and (time.time() - last_retry_time) > 4.0
                            ):
                                cache_cleared_retry = True
                                ig_log(
                                    f"Instagram showed '{err_text}' after trying credentials. Clearing browser cache/cookies and trying again..."
                                )
                                speak_native(
                                    f"Instagram is showing {err_text}. I am clearing the browser cache now and trying again."
                                )
                                try:
                                    ctx.clear_cookies()
                                except Exception:
                                    pass
                                try:
                                    page.evaluate(
                                        "() => { try { localStorage.clear(); sessionStorage.clear(); } catch(e) {} }"
                                    )
                                except Exception:
                                    pass
                                clear_browser_profile_cache(
                                    BROWSER_PROFILE_DIR, include_http_cache=True
                                )
                                current_identifier_index = 0
                                password_typed = False
                                last_retry_time = time.time()
                                try:
                                    page.goto(
                                        "https://www.instagram.com/accounts/login/",
                                        timeout=20000,
                                        wait_until="domcontentloaded",
                                    )
                                    page.wait_for_timeout(2000)
                                except Exception:
                                    pass
                except Exception:
                    pass

                # 3.5. Autonomously solve Meta Text CAPTCHA if encountered
                is_text_captcha = "text_captcha" in cur_url
                if not is_text_captcha:
                    captcha_heading = page.query_selector(
                        'h2:has-text("Enter the characters"), div:has-text("Enter the characters you see"), span:has-text("Enter the characters you see")'
                    )
                    if captcha_heading and captcha_heading.is_visible():
                        is_text_captcha = True

                if is_text_captcha:
                    solved = solve_text_captcha_with_gemini(page)
                    if solved:
                        page.wait_for_timeout(2500)
                    continue

                # 4. Handle 2FA modal selection
                is_method_modal = False
                modal_dialog = page.query_selector(
                    'div[role="dialog"], div[aria-modal="true"]'
                )
                if modal_dialog and modal_dialog.is_visible():
                    is_method_modal = True
                else:
                    modal_title = page.query_selector(
                        'h2:has-text("Choose a way to confirm"), div:has-text("Choose a way to confirm"), span:has-text("confirmation methods")'
                    )
                    if modal_title and modal_title.is_visible():
                        is_method_modal = True

                if is_method_modal and not totp_typed:
                    try:
                        scope = (
                            modal_dialog
                            if (modal_dialog and modal_dialog.is_visible())
                            else page
                        )
                        scope_text = scope.evaluate(
                            "() => document.body.innerText || ''"
                        ).lower()

                        if (
                            "authentication app" not in scope_text
                            and "whatsapp" not in scope_text
                        ):
                            ig_log("2FA method modal is loading options skeleton...")
                            page.wait_for_timeout(1000)
                        else:
                            if totp_secret:
                                app_opt = None
                                for sel in [
                                    'div[role="dialog"] label:has-text("Authentication app")',
                                    'div[role="dialog"] div:has-text("Authentication app"):has-text("Get a code")',
                                    'div[role="dialog"] div[role="radio"]:has-text("Authentication app")',
                                    'label:has-text("Authentication app")',
                                    'div:has-text("Authentication app"):has-text("Get a code")',
                                    'span:has-text("Authentication app")',
                                ]:
                                    el = page.query_selector(sel)
                                    if el and el.is_visible():
                                        app_opt = el
                                        break

                                if app_opt:
                                    try:
                                        app_opt.click()
                                    except Exception:
                                        app_opt.evaluate(
                                            "el => el.closest('label, div[role=\"radio\"], div')?.click() || el.click()"
                                        )
                                    page.wait_for_timeout(600)

                                    try:
                                        radios = scope.query_selector_all(
                                            'input[type="radio"]'
                                        )
                                        if len(radios) >= 2:
                                            radios[1].check(force=True)
                                    except Exception:
                                        pass

                                    try:
                                        page.screenshot(
                                            path=str(
                                                CACHE_INS_DIR
                                                / "ig_modal_selected.png"
                                            )
                                        )
                                    except Exception:
                                        pass

                                    m_cont = scope.query_selector(
                                        'div[role="button"]:has-text("Continue"), button:has-text("Continue"), button[type="submit"]'
                                    )
                                    if m_cont and m_cont.is_visible():
                                        try:
                                            m_cont.click()
                                        except Exception:
                                            m_cont.evaluate("el => el.click()")
                                        ig_log(
                                            "Auto-selected 'Authentication app' and clicked Continue in 2FA modal."
                                        )
                                        page.wait_for_timeout(2500)
                            else:
                                wa_opt = scope.query_selector(
                                    'div:has-text("WhatsApp"), label:has-text("WhatsApp")'
                                )
                                if wa_opt and wa_opt.is_visible():
                                    try:
                                        wa_opt.click()
                                    except Exception:
                                        wa_opt.evaluate("el => el.click()")
                                    page.wait_for_timeout(400)
                                    m_cont = scope.query_selector(
                                        'div[role="button"]:has-text("Continue"), button:has-text("Continue")'
                                    )
                                    if m_cont and m_cont.is_visible():
                                        m_cont.click()
                                        ig_log(
                                            "Auto-selected 'WhatsApp' option in 2FA modal dialog."
                                        )
                                        page.wait_for_timeout(2000)
                    except Exception as ex:
                        ig_log(f"2FA modal selection notice: {ex}")

                    continue

                # 5. Handle 2FA prompt (Authenticator App vs WhatsApp)
                two_factor_input = page.query_selector(
                    'input[placeholder="Code"], input[placeholder*="code" i], input[name="verificationCode"], input[aria-label*="Security Code"], input[name="code"], input[type="text"]:not([name="email"])'
                )
                if (
                    two_factor_input
                    and two_factor_input.is_visible()
                    and (
                        "two_step" in cur_url
                        or "two_factor" in cur_url
                        or "challenge" in cur_url
                    )
                ):
                    page_text = ""
                    try:
                        page_text = page.evaluate(
                            "() => document.body.innerText || ''"
                        ).lower()
                        page.screenshot(path=str(CACHE_INS_DIR / "ig_live_2fa.png"))
                    except Exception:
                        pass

                    is_whatsapp_screen = any(
                        k in page_text
                        for k in (
                            "whatsapp",
                            "we sent a code to your whatsapp",
                            "check your whatsapp",
                            "sent to your phone",
                        )
                    )
                    is_totp_screen = (
                        any(
                            k in page_text
                            for k in (
                                "authenticator",
                                "authentication app",
                                "duo",
                                "google authenticator",
                                "confirmation code",
                                "code from your app",
                            )
                        )
                        and not is_whatsapp_screen
                    )

                    if is_totp_screen and totp_secret:
                        if not two_fa_spoken:
                            speak_native(
                                "Instagram is requesting Authenticator 2FA code. Generating RFC 6238 TOTP code."
                            )
                            two_fa_spoken = True
                            ig_log(
                                "Detected Authenticator 2FA prompt. Generating TOTP code..."
                            )

                        code = generate_totp_code(totp_secret)
                        cur_val = two_factor_input.input_value()
                        if code and cur_val != code:
                            try:
                                trust_cb = page.query_selector(
                                    'input[type="checkbox"], input[name="checkbox"]'
                                )
                                if trust_cb and not trust_cb.is_checked():
                                    trust_cb.click()
                            except Exception:
                                pass

                            two_factor_input.fill("")
                            page.wait_for_timeout(random.randint(100, 250))
                            _human_type(two_factor_input, code)
                            page.wait_for_timeout(random.randint(300, 500))
                            confirm_btn = page.query_selector(
                                'div[role="button"]:has-text("Continue"), button:has-text("Continue"), div[role="button"]:has-text("Confirm"), button:has-text("Confirm"), input[type="submit"]'
                            )
                            if confirm_btn and confirm_btn.is_visible():
                                try:
                                    confirm_btn.click()
                                except Exception:
                                    confirm_btn.evaluate("el => el.click()")
                            else:
                                try:
                                    two_factor_input.press("Enter")
                                except Exception:
                                    pass
                            totp_typed = True
                            ig_log(
                                f"Auto-filled Google Authenticator RFC 6238 TOTP code: {code}"
                            )
                            speak_native(f"Auto-filled Authenticator code: {code}.")
                            page.wait_for_timeout(2500)
                            try:
                                page.screenshot(
                                    path=str(
                                        CACHE_INS_DIR / "ig_after_totp_submit.png"
                                    )
                                )
                            except Exception:
                                pass

                    elif is_whatsapp_screen or not totp_secret:
                        if whatsapp_first_detected_time is None:
                            whatsapp_first_detected_time = time.time()

                        if not two_fa_spoken:
                            speak_native(
                                "Instagram is requesting WhatsApp 2FA verification. Monitoring Hermes Gateway WhatsApp messages."
                            )
                            two_fa_spoken = True
                            ig_log(
                                "Detected WhatsApp 2FA prompt. Monitoring Hermes state.db for incoming WhatsApp code..."
                            )

                        wa_code = fetch_hermes_whatsapp_2fa_code(login_start_time)
                        if wa_code and not totp_typed:
                            try:
                                trust_cb = page.query_selector(
                                    'input[type="checkbox"], input[name="checkbox"]'
                                )
                                if trust_cb and not trust_cb.is_checked():
                                    trust_cb.click()
                            except Exception:
                                pass

                            two_factor_input.fill("")
                            page.wait_for_timeout(random.randint(100, 250))
                            _human_type(two_factor_input, wa_code)
                            page.wait_for_timeout(random.randint(300, 500))
                            confirm_btn = page.query_selector(
                                'div[role="button"]:has-text("Continue"), button:has-text("Continue"), div[role="button"]:has-text("Confirm"), button:has-text("Confirm"), input[type="submit"]'
                            )
                            if confirm_btn and confirm_btn.is_visible():
                                try:
                                    confirm_btn.click()
                                except Exception:
                                    confirm_btn.evaluate("el => el.click()")
                            else:
                                try:
                                    two_factor_input.press("Enter")
                                except Exception:
                                    pass
                            totp_typed = True
                            ig_log(
                                f"Auto-filled Instagram 2FA WhatsApp code from Hermes: {wa_code}"
                            )
                            speak_native(
                                f"Instagram 2FA verification code received on WhatsApp: {wa_code}. Auto-filling now."
                            )
                            page.wait_for_timeout(2500)
                        elif (
                            totp_secret
                            and not totp_typed
                            and (time.time() - whatsapp_first_detected_time > 5.0)
                        ):
                            ig_log(
                                "WhatsApp 2FA code not received within 5s. Clicking 'Try another way' to switch to Authenticator app..."
                            )
                            try_btn = page.query_selector(
                                'div[role="button"]:has-text("Try another way"), button:has-text("Try another way")'
                            )
                            if try_btn and try_btn.is_visible():
                                try:
                                    try_btn.click()
                                except Exception:
                                    try_btn.evaluate("el => el.click()")
                                page.wait_for_timeout(1500)

                # 6. Handle "Save Your Login Info?" / "Turn on Notifications" dialogs
                for dismiss_sel in [
                    'button:has-text("Save info")',
                    'div[role="button"]:has-text("Save info")',
                    'button:has-text("Not now")',
                    'button:has-text("Not Now")',
                    'div[role="button"]:has-text("Not now")',
                    'div[role="button"]:has-text("Not Now")',
                    'button:has-text("Cancel")',
                    'div[role="button"]:has-text("Cancel")',
                ]:
                    try:
                        d_btn = page.query_selector(dismiss_sel)
                        if d_btn and d_btn.is_visible():
                            d_btn.evaluate("el => el.click()")
                            page.wait_for_timeout(500)
                    except Exception:
                        pass

            except Exception as exc:
                if "closed" in str(exc).lower():
                    ig_log("Browser window was closed by user.")
                    break

            time.sleep(1)

        try:
            ctx.close()
        except Exception:
            pass
        if not logged_in:
            ig_log("[NOTICE] Browser login ended without full authentication.")
        return logged_in


def launch_browser_login(headless: bool = False) -> bool:
    """
    Safe entrypoint for browser login:
    Spawns an isolated thread if invoked inside a running asyncio event loop
    to prevent Playwright Sync API loop collisions.
    """
    try:
        import asyncio
        loop = asyncio.get_running_loop()
        if loop and loop.is_running():
            res_box = {"ok": False}

            def _worker() -> None:
                try:
                    asyncio.set_event_loop(None)
                except Exception:
                    pass
                res_box["ok"] = _launch_browser_login_impl(headless=headless)

            th = threading.Thread(
                target=_worker, daemon=True, name="IG-Login-CleanThread"
            )
            th.start()
            th.join(timeout=300)
            return res_box["ok"]
    except (RuntimeError, AttributeError):
        pass
    return _launch_browser_login_impl(headless=headless)
