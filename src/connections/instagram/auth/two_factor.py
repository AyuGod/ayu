"""
connections/instagram/auth/two_factor.py
═══════════════════════════════════════════════════════════════════════════════
Hermes / WhatsApp 2FA verification code extraction bridge.
"""

from __future__ import annotations

from typing import Optional


def fetch_hermes_whatsapp_2fa_code(
    start_time: float, baseline_id: int = 0
) -> Optional[str]:
    """
    Extracts an incoming Instagram 2FA verification code received on WhatsApp
    by delegating to Luna's WhatsAppService.
    """
    # try:
    #     from services.whatsapp_service import WhatsAppService
    #     code = WhatsAppService.get_instance().extract_verification_code(
    #         service_keywords=(
    #             "instagram",
    #             "meta",
    #             "code",
    #             "security",
    #             "verify",
    #             "verification",
    #             "login",
    #         ),
    #         start_time=start_time,
    #     )
    #     if code:
    #         ig_log(f"WhatsApp 2FA verification code received: {code}")
    #         return code
    # except Exception as ex:
    #     ig_log(f"WhatsApp 2FA extraction note: {ex}")
    return None
