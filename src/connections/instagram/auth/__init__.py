"""
connections/instagram/auth package
═══════════════════════════════════════════════════════════════════════════════
Authentication, TOTP generation, WhatsApp 2FA bridge, and CAPTCHA solving.
"""

from .captcha import solve_text_captcha_with_gemini
from .login import (
    _auth_lock,
    _launch_browser_login_impl,
    _login_active,
    _login_completed_event,
    launch_browser_login,
)
from .totp import generate_totp_code
from .two_factor import fetch_hermes_whatsapp_2fa_code

__all__ = [
    "generate_totp_code",
    "fetch_hermes_whatsapp_2fa_code",
    "solve_text_captcha_with_gemini",
    "launch_browser_login",
    "_launch_browser_login_impl",
    "_auth_lock",
    "_login_active",
    "_login_completed_event",
]
