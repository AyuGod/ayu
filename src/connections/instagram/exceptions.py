"""
connections/instagram/exceptions.py
═══════════════════════════════════════════════════════════════════════════════
Custom exception classes for the Instagram connection subsystem.
"""


class InstagramSessionExpired(Exception):
    """Raised when an active Instagram session has expired, requiring automated re-login."""
