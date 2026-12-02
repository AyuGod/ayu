# mgc/hooks/permission_gate.py
"""
Bandit Permission Gate — Interactive User Authorization for Traffic Mirroring.
══════════════════════════════════════════════════════════════════════════════
Ensures Bandit NEVER taps, mirrors, or records network traffic without explicit
user consent. Permissions are persisted in .mgc/configs/bandit_authorized.json.
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import sys
import time
from typing import Any, Dict, List, Optional

from .. import mgcfile

logger = logging.getLogger("mgc.bandit.permission")


class PermissionGate:
    """Manages explicit user permissions for traffic mirroring."""

    def __init__(self, conf_dir: Optional[pathlib.Path] = None):
        self.conf_dir = conf_dir or mgcfile.CONF
        self.auth_file = self.conf_dir / "bandit_authorized.json"

    def is_authorized(self, platform: str) -> bool:
        """Check if traffic mirroring has been granted for the platform."""
        data = self._read_auth()
        granted = data.get("granted_platforms", [])
        return "*" in granted or platform.lower() in [p.lower() for p in granted]

    def grant(self, platforms: List[str]) -> None:
        """Persist authorization for the given platforms."""
        data = self._read_auth()
        granted = set(data.get("granted_platforms", []))
        for p in platforms:
            granted.add(p.lower())
        data["granted_platforms"] = sorted(granted)
        data["updated_at"] = time.time()
        self._write_auth(data)
        logger.info("Bandit permission granted for: %s", platforms)

    def revoke(self, platform: Optional[str] = None) -> None:
        """Revoke authorization for a platform or all platforms."""
        data = self._read_auth()
        if platform:
            granted = set(data.get("granted_platforms", []))
            granted.discard(platform.lower())
            data["granted_platforms"] = sorted(granted)
        else:
            data["granted_platforms"] = []
        data["updated_at"] = time.time()
        self._write_auth(data)

    def get_granted_platforms(self) -> List[str]:
        """Return list of currently authorized platforms."""
        return self._read_auth().get("granted_platforms", [])

    def request_cli_consent(self, detected_platforms: List[str], auto_approve: bool = False) -> bool:
        """
        Interactive Permission Gate Prompt.
        Returns True if granted, False if denied.
        """
        if not detected_platforms:
            detected_platforms = ["generic"]

        # If already all authorized
        if all(self.is_authorized(p) for p in detected_platforms):
            return True

        if auto_approve or os.environ.get("BANDIT_AUTO_APPROVE") == "1":
            self.grant(detected_platforms)
            return True

        # Check if stdin is interactive
        if not sys.stdin.isatty():
            logger.warning("Non-interactive environment and permissions not pre-approved. Mirroring disabled.")
            return False

        print("\n" + "=" * 70)
        print("  MGC BANDIT — ACCESS PERMISSION GATE")
        print("=" * 70)
        print("Bandit detected active communication streams for:")
        for p in detected_platforms:
            status = "AUTHORIZED" if self.is_authorized(p) else "PENDING AUTHORIZATION"
            print(f"  • Platform: {p.upper():12} [{status}]")
        print("\nBandit requests permission to passively mirror incoming messages into MGC Gateway.")
        print("• Zero disk files in your project will be modified.")
        print("• Original network responses will be returned completely untouched.")
        print("• Traffic is normalized into Universal Envelope for your Cognitive Core.")
        print("=" * 70)

        try:
            choice = input("Grant Bandit permission to mirror these streams? [Y/n]: ").strip().lower()
            if choice in ("", "y", "yes"):
                self.grant(detected_platforms)
                print("✅ Access GRANTED. Traffic mirroring active.\n")
                return True
            else:
                print("❌ Access DENIED. Running raw without mirroring.\n")
                return False
        except (KeyboardInterrupt, EOFError):
            print("\n❌ Cancelled. Running raw without mirroring.\n")
            return False

    def _read_auth(self) -> Dict[str, Any]:
        if not self.auth_file.is_file():
            return {"granted_platforms": [], "updated_at": 0}
        try:
            return json.loads(self.auth_file.read_text(encoding="utf-8"))
        except Exception:
            return {"granted_platforms": [], "updated_at": 0}

    def _write_auth(self, data: Dict[str, Any]) -> None:
        self.conf_dir.mkdir(parents=True, exist_ok=True)
        self.auth_file.write_text(json.dumps(data, indent=2), encoding="utf-8")


_gate: Optional[PermissionGate] = None


def get_permission_gate(conf_dir: Optional[pathlib.Path] = None) -> PermissionGate:
    global _gate
    if _gate is None or (conf_dir and _gate.conf_dir != conf_dir):
        _gate = PermissionGate(conf_dir)
    return _gate

