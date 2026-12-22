"""
A.Y.U. Cognitive Engine — Privacy & Sensitivity Gate (Ladder Gate #3)
═════════════════════════════════════════════════════════════════════
Deterministic hard-veto guard for passive UIA/OCR screen inspection.
Always runs BEFORE and AFTER text extraction:
  - Password / Credential UI / SENSITIVE category windows
  - Incognito / InPrivate / Private Browsing windows
  - Personal messaging DMs (metadata only — never reads chat text passively)
  - Banking, checkout, payment, 2FA, and password-vault titles or text leaks
"""

from __future__ import annotations

from dataclasses import dataclass

# Processes whose message contents must never be read passively by UIA/OCR.
DEFAULT_BLOCKED_PROCESSES: frozenset[str] = frozenset({
    "whatsapp.exe",
    "telegram.exe",
    "signal.exe",
    "discord.exe",
    "bitwarden.exe",
    "1password.exe",
    "keepass.exe",
    "keepassxc.exe",
    "lastpass.exe",
    "dashlane.exe",
})

# Window-title substrings that trigger an immediate hard veto.
DEFAULT_BLOCKED_TITLE_KEYWORDS: tuple[str, ...] = (
    "inprivate",
    "incognito",
    "private browsing",
    "tor browser",
    "online banking",
    "netbanking",
    "internet banking",
    "checkout",
    "payment gateway",
    "one-time password",
    "enter password",
    "two-factor",
    "2fa",
    "authenticator",
    "bitwarden",
    "1password",
    "keepass",
    "credential",
    "secret key",
    "recovery phrase",
    "seed phrase",
)

# Text-body substrings checked AFTER UIA/OCR extraction to catch silent leaks.
DEFAULT_BLOCKED_BODY_KEYWORDS: tuple[str, ...] = (
    "one-time password",
    "verification code",
    "security code",
    "cvv",
    "card number",
    "routing number",
    "recovery phrase",
    "seed phrase",
    "private key",
    "-----begin ",
    "api_key=",
    "bearer ",
)


@dataclass(frozen=True)
class PrivacyVerdict:
    """Result of evaluating a window or extracted text against the privacy gate."""

    blocked: bool
    reason: str = ""


def evaluate_privacy_gate(
    *,
    process_name: str = "",
    window_title: str = "",
    category: str = "",
    is_sensitive: bool = False,
    extra_blocked_processes: tuple[str, ...] = (),
    extra_blocked_keywords: tuple[str, ...] = (),
) -> PrivacyVerdict:
    """Evaluate Gate #3 before invoking UIA or OCR readers."""
    if is_sensitive:
        return PrivacyVerdict(blocked=True, reason="sensitive_flag")
    if (category or "").strip().upper() == "SENSITIVE":
        return PrivacyVerdict(blocked=True, reason="sensitive_category")

    proc_low = (process_name or "").strip().lower()
    if proc_low:
        if proc_low in DEFAULT_BLOCKED_PROCESSES or proc_low in {
            p.lower() for p in extra_blocked_processes
        }:
            return PrivacyVerdict(blocked=True, reason=f"blocked_process:{proc_low}")

    title_low = (window_title or "").strip().lower()
    if title_low:
        for kw in (*DEFAULT_BLOCKED_TITLE_KEYWORDS, *(k.lower() for k in extra_blocked_keywords)):
            if kw and kw in title_low:
                return PrivacyVerdict(blocked=True, reason=f"blocked_title:{kw}")

    return PrivacyVerdict(blocked=False, reason="clear")


def check_extracted_text_privacy(
    text: str,
    *,
    extra_blocked_keywords: tuple[str, ...] = (),
) -> PrivacyVerdict:
    """Post-extraction leak check on UIA/OCR text before storing or speaking."""
    low = (text or "").lower()
    if not low:
        return PrivacyVerdict(blocked=False, reason="empty")
    for kw in (*DEFAULT_BLOCKED_BODY_KEYWORDS, *(k.lower() for k in extra_blocked_keywords)):
        if kw and kw in low:
            return PrivacyVerdict(blocked=True, reason=f"sensitive_text:{kw}")
    return PrivacyVerdict(blocked=False, reason="clear")


__all__ = [
    "DEFAULT_BLOCKED_BODY_KEYWORDS",
    "DEFAULT_BLOCKED_PROCESSES",
    "DEFAULT_BLOCKED_TITLE_KEYWORDS",
    "PrivacyVerdict",
    "check_extracted_text_privacy",
    "evaluate_privacy_gate",
]

