"""
connections/instagram/auth/totp.py
═══════════════════════════════════════════════════════════════════════════════
RFC 6238 Time-based One-Time Password (TOTP) generator for Instagram 2FA.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import struct
import time
from typing import Optional

from ..config import ig_log


def generate_totp_code(secret: str) -> Optional[str]:
    """Generates a standard 6-digit TOTP code from an authenticator secret (RFC 6238)."""
    try:
        cleaned = re.sub(r"[^A-Z2-7]", "", str(secret).upper())
        if not cleaned or cleaned.startswith("YOUR"):
            return None
        padding = (8 - len(cleaned) % 8) % 8
        cleaned += "=" * padding
        key = base64.b32decode(cleaned, casefold=True)
        counter = int(time.time() // 30)
        msg = struct.pack(">Q", counter)
        digest = hmac.new(key, msg, hashlib.sha1).digest()
        offset = digest[19] & 0xF
        code = (
            struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
        ) % 1000000
        return f"{code:06d}"
    except Exception as exc:
        ig_log(f"TOTP calculation error: {exc}")
        return None
