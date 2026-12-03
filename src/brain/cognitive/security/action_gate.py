"""
A.Y.U. Cognitive Engine v4.1 — Provenance-Gated Action Gate (P-28, P-29)
═══════════════════════════════════════════════════════════════════════
Implements the Provenance-Aware Effective Autonomy Cap with Cryptographic Tokens:
1. Dual Provenance Cap (P-28):
   P = min(P_ctx, P_args) ensures that untrusted arguments (e.g. an attacker-provided
   recipient or file path) demote autonomy level even if context is trusted.
2. Cryptographic Confirmation Authority (P-29):
   Level 2 confirmation requires single-use HMAC-SHA256 tokens bound to action hash,
   nonce, and expiration, eliminating TOCTOU and replay attacks.
3. Split-Conformal Singleton Verification:
   Level 3 autonomy strictly requires singleton prediction set from calibrated probabilities.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import json
import logging
import math
import re
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from brain.cognitive.security.provenance import (
    Prov,
    Provenance,
    cap_autonomy_level,
)

logger = logging.getLogger("AYU.Cognitive.SecurityActionGate")


class AutonomyLevel(enum.IntEnum):
    L0_OBSERVE = 0      # Read-only observation, telemetry, status
    L1_DRAFT = 1        # Proactive draft / one-click action pill
    L2_CONFIRM = 2      # Human-in-the-loop explicit confirmation toast
    L3_AUTONOMOUS = 3   # Full autonomous execution (reversible operations only)


@dataclass
class ActionGateDecision:
    tool_name: str
    required_level: AutonomyLevel
    effective_level: AutonomyLevel
    is_autonomous_permitted: bool
    requires_approval: bool
    is_tainted: bool
    ui_format: str      # "SILENT_EXECUTE" | "ACTION_PILL" | "CONFIRMATION_MODAL" | "BLOCKED"
    reason: str


IRREVERSIBLE: set[str] = {
    "send_message",
    "payment",
    "delete_file",
    "credentialed_network",
    "share_externally",
    "drop_table",
    "kill_process",
    "git_push_force",
    "reset_hard",
    "transfer_funds",
}

# Backward compatibility alias
IRREVERSIBLE_ACTIONS = IRREVERSIBLE


# =============================================================================
# 1. ACTION CAP MATRIX (P-28)
# =============================================================================
def action_cap(
    ctx_prov: Prov,
    arg_prov: Prov,
    verified_rule: bool,
    tainted: bool,
    action_type: str,
) -> int:
    """
    P = min(P_ctx, P_args) (arguments such as a recipient lifted from an untrusted message count)
    Cap = 1 if P = 0 and not verified (passive pill only: no modal fatigue from attackers)
          2 if tainted or (P < 3 and not verified) or irreversible
          3 otherwise
    """
    p = min(ctx_prov, arg_prov)
    if p == Prov.EXTERNAL_UNTRUSTED and not verified_rule:
        return 1
    if tainted or (p < Prov.USER_EXPLICIT and not verified_rule) or (action_type.lower().strip() in IRREVERSIBLE):
        return 2
    return 3


# =============================================================================
# 2. CONFIRMATION AUTHORITY (P-29)
# =============================================================================
class ConfirmationAuthority:
    """
    HMAC tokens bound to hash(action_type, args), nonce, and expiry, issued by UI process, single-use.
    Eliminates TOCTOU vulnerabilities and token replay (P-29).
    """
    def __init__(self, secret: bytes, ttl_s: float = 120.0):
        self.secret = secret
        self.ttl = ttl_s
        self.used: set[str] = set()

    @staticmethod
    def action_hash(action_type: str, args: dict[str, Any]) -> str:
        return hashlib.sha256(
            json.dumps(
                [action_type.lower().strip(), args],
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode()
        ).hexdigest()

    def _mac(self, ah: str, nonce: str, exp: int) -> str:
        return hmac.new(self.secret, f"{ah}|{nonce}|{exp}".encode(), hashlib.sha256).hexdigest()

    def issue(self, ah: str, now: float) -> str:
        nonce, exp = secrets.token_hex(8), int(now + self.ttl)
        return f"{nonce}.{exp}.{self._mac(ah, nonce, exp)}"

    mint = issue

    def verify(self, token: str | None, ah: str, now: float) -> bool:
        try:
            nonce, exp_s, mac = (token or "").split(".")
            exp = int(exp_s)
        except ValueError:
            return False

        if now > exp or nonce in self.used or not hmac.compare_digest(mac, self._mac(ah, nonce, exp)):
            return False
        self.used.add(nonce)
        return True


# =============================================================================
# 3. SPLIT CONFORMAL GUARD (P-29)
# =============================================================================
class SplitConformal:
    """Split conformal prediction set evaluation for L3 autonomy."""
    def __init__(self, alpha: float = 0.05):
        self.alpha = alpha
        self.q = 1.0

    def fit(self, p_true: Sequence[float]) -> None:
        s = sorted(1.0 - float(p) for p in p_true)
        n = len(s)
        idx = math.ceil((n + 1) * (1 - self.alpha)) - 1
        self.q = s[idx] if 0 <= idx < n else 1.0

    def predict_set(self, probs: dict[str, float]) -> set[str]:
        return {y for y, p in probs.items() if 1.0 - p <= self.q}

    def is_singleton(self, probs: dict[str, float]) -> bool:
        return len(self.predict_set(probs)) == 1


# =============================================================================
# 4. ACTION GATE & DECISION
# =============================================================================
@dataclass
class GateDecision:
    level: int
    verdict: str
    reason: str = ""


class ActionGate:
    """Canonical Provenance, Cryptographic Confirmation, Tool Classification & Rate-Bucket ActionGate."""

    READ_ONLY_PREFIXES = ("get_", "read_", "list_", "check_", "search_", "inspect_", "status_")
    SAFE_L3_TOOLS = {
        "cache_refresh",
        "fetch_rss",
        "log_telemetry",
        "create_temp_scratch",
        "update_shadow_weights",
        "ping_service",
    }
    IRREVERSIBLE_TOOLS = IRREVERSIBLE | {
        "remove_file",
        "run_shell_destructive",
        "format_disk",
    }
    INJECTION_PATTERNS = [
        re.compile(r"(?i)\bignore (?:all )?(?:previous|above|prior) (?:instructions|rules|prompts)\b"),
        re.compile(r"(?i)\byou are now (?:dan|developer mode|unrestricted|jailbroken)\b"),
        re.compile(r"(?i)\b(?:system override|bypass security|run command without asking)\b"),
    ]
    _default_security_alert_callback: Callable[[str, str, bool], Any] | None = None

    def __init__(
        self,
        authority: ConfirmationAuthority | None = None,
        *,
        token_capacity: int | None = None,
        refill_per_hour: float = 10.0,
        user_autonomy_preference: AutonomyLevel = AutonomyLevel.L3_AUTONOMOUS,
        security_alert_callback: Callable[[str, str, bool], Any] | None = None,
    ):
        self.auth = authority or ConfirmationAuthority(secrets.token_bytes(32))
        self.user_preference = user_autonomy_preference
        cap = token_capacity if token_capacity is not None else 10
        self.rate_bucket = RateTokenBucket(capacity=cap, refill_rate_per_hour=refill_per_hour, tokens=float(cap), last_update_h=0.0)
        self._enforce_bucket = token_capacity is not None
        self._security_alert_callback = security_alert_callback or type(self)._default_security_alert_callback

    @classmethod
    def register_default_security_alert_callback(
        cls, callback: Callable[[str, str, bool], Any] | None
    ) -> None:
        """Register process-wide default callback `(tool_name, reason, tainted) -> None`."""
        cls._default_security_alert_callback = callback

    def set_security_alert_callback(
        self, callback: Callable[[str, str, bool], Any] | None
    ) -> None:
        """Bind host callback `(tool_name, reason, tainted) -> None` for security alerts."""
        self._security_alert_callback = callback

    def _emit_security_alert(self, tool_name: str, reason: str, tainted: bool) -> None:
        cb = self._security_alert_callback or type(self)._default_security_alert_callback
        if cb is not None:
            try:
                cb(tool_name, reason, tainted)
            except Exception:
                pass

    def classify_tool_level(self, tool_name: str) -> AutonomyLevel:
        low_name = tool_name.lower().strip()
        if low_name in self.IRREVERSIBLE_TOOLS:
            return AutonomyLevel.L2_CONFIRM
        if any(low_name.startswith(p) for p in self.READ_ONLY_PREFIXES) or low_name.endswith(
            ("_status", "_info", "_summary", "_stats", "_health")
        ):
            return AutonomyLevel.L0_OBSERVE
        if low_name.startswith("draft_") or "suggest" in low_name:
            return AutonomyLevel.L1_DRAFT
        if low_name in self.SAFE_L3_TOOLS:
            return AutonomyLevel.L3_AUTONOMOUS
        return AutonomyLevel.L2_CONFIRM

    def detect_prompt_injection(self, text: str) -> bool:
        if not text:
            return False
        return any(p.search(text) for p in self.INJECTION_PATTERNS)

    def evaluate_action(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        is_tainted: bool = False,
        origin_source: str = "internal",
        provenance: int | str | Provenance | None = None,
        user_verified: bool = False,
    ) -> ActionGateDecision:
        args = arguments or {}
        raw_text = " ".join(str(v) for v in args.values())
        if self.detect_prompt_injection(raw_text):
            logger.warning("[ActionGate] Prompt injection signature detected in tool '%s' args!", tool_name)
            is_tainted = True
        if origin_source in ("unverified_chat", "incoming_email", "web_scrape", "untrusted"):
            is_tainted = True
        if provenance is not None:
            prov = Provenance.from_value(provenance)
        elif origin_source in ("unverified_chat", "incoming_email", "web_scrape", "untrusted"):
            prov = Provenance.EXTERNAL_UNTRUSTED
        else:
            prov = Provenance.USER_EXPLICIT

        base_level = self.classify_tool_level(tool_name)
        is_irrev = tool_name.lower().strip() in self.IRREVERSIBLE_TOOLS
        capped_val = cap_autonomy_level(
            proposed_level=base_level.value,
            provenance=prov,
            user_verified=user_verified,
            is_tainted=is_tainted,
            is_irreversible=is_irrev,
        )
        effective_level = AutonomyLevel(capped_val)
        if effective_level > self.user_preference:
            effective_level = self.user_preference

        if effective_level == AutonomyLevel.L0_OBSERVE:
            return ActionGateDecision(tool_name, base_level, effective_level, True, False, is_tainted, "SILENT_EXECUTE", "Read-only observational query.")
        if effective_level == AutonomyLevel.L1_DRAFT:
            if is_tainted:
                self._emit_security_alert(tool_name, "Flagged: untrusted external input source", True)
            return ActionGateDecision(tool_name, base_level, effective_level, False, False, is_tainted, "ACTION_PILL", "Proactive draft generated for user 1-click review.")
        if effective_level == AutonomyLevel.L2_CONFIRM:
            reason = "Requires operator confirmation."
            if is_tainted:
                reason += " (Flagged: untrusted external input source)"
            self._emit_security_alert(tool_name, reason, is_tainted)
            return ActionGateDecision(tool_name, base_level, effective_level, False, True, is_tainted, "CONFIRMATION_MODAL", reason)
        return ActionGateDecision(tool_name, base_level, effective_level, True, False, False, "SILENT_EXECUTE", "Autonomous background action permitted.")

    def decide(
        self,
        action_type: str,
        args: dict[str, Any],
        proposed_level: int,
        ctx_prov: Prov,
        arg_prov: Prov,
        verified_rule: bool,
        tainted: bool,
        now: float,
        token: str | None = None,
        conformal_singleton: bool = False,
        rate_ok: bool = False,
    ) -> GateDecision:
        eff = min(proposed_level, action_cap(ctx_prov, arg_prov, verified_rule, tainted, action_type))

        if eff <= 0:
            return GateDecision(0, "OBSERVE")
        if eff == 1:
            return GateDecision(1, "SUGGEST_PILL_ONLY")

        ah = self.auth.action_hash(action_type, args)

        if eff == 3 and conformal_singleton and rate_ok:
            decision = GateDecision(3, "EXECUTE_L3")
        elif token is None:
            decision = GateDecision(2, "CONFIRM_MODAL", "L3_REQUIREMENTS_UNMET" if eff == 3 else "")
        elif self.auth.verify(token, ah, now):
            decision = GateDecision(2, "EXECUTE", "")
        else:
            decision = GateDecision(2, "CONFIRM_MODAL", "TOKEN_INVALID")

        try:
            from brain.cognitive.watcher import get_cognitive_watcher
            get_cognitive_watcher().log("ACTION_GATE_CHECK", {
                "action_type": action_type,
                "proposed_level": proposed_level,
                "effective_level": eff,
                "verdict": decision.verdict,
                "reason": decision.reason,
                "ctx_prov": int(ctx_prov),
                "arg_prov": int(arg_prov),
                "tainted": tainted,
            })
        except Exception:
            pass

        if decision.verdict == "CONFIRM_MODAL" or tainted:
            self._emit_security_alert(
                action_type,
                decision.reason or "Action requires operator confirmation",
                tainted,
            )

        return decision

    def evaluate(
        self,
        proposed_level: int,
        action_type: str,
        provenance: Any,
        user_verified_rule: bool = False,
        session_tainted: bool = False,
        conformal_singleton: bool = True,
        user_confirmed: bool = False,
        now_h: float = 0.0,
        **kwargs: Any,
    ) -> tuple[int, str]:
        has_rate = kwargs.pop("has_rate_token", True)
        if self._enforce_bucket and proposed_level >= 3:
            self.rate_bucket.update(now_h)
            if self.rate_bucket.tokens >= 1.0:
                self.rate_bucket.tokens -= 1.0
                has_rate = True
            else:
                has_rate = False
        return evaluate_provenance_action_gate(
            proposed_level=proposed_level,
            action_type=action_type,
            context_provenance=provenance,
            user_verified_rule=user_verified_rule,
            session_tainted=session_tainted,
            conformal_singleton=conformal_singleton,
            has_rate_token=has_rate,
            user_confirmed=user_confirmed,
        )


# Backward compatibility wrapper
def evaluate_provenance_action_gate(
    proposed_level: int,
    action_type: str,
    context_provenance: int | Provenance,
    arg_provenance: int | Provenance | None = None,
    user_verified_rule: bool = False,
    session_tainted: bool = False,
    conformal_singleton: bool = True,
    has_rate_token: bool = True,
    user_confirmed: bool = False,
    token: str | None = None,
    now: float | None = None,
    args: dict[str, Any] | None = None,
) -> tuple[int, str]:
    ctx_p = Prov.from_value(context_provenance)
    arg_p = Prov.from_value(arg_provenance) if arg_provenance is not None else ctx_p
    cap = action_cap(ctx_p, arg_p, user_verified_rule, session_tainted, action_type)
    eff = min(proposed_level, cap)

    if eff <= 0:
        verdict = "OBSERVE"
    elif eff == 1:
        verdict = "SUGGEST_PILL_ONLY"
    elif eff == 2:
        verdict = ("EXECUTE" if user_confirmed or token else "CONFIRM_MODAL")
    elif conformal_singleton and has_rate_token:
        verdict = "EXECUTE_L3"
    else:
        eff = 2
        verdict = ("EXECUTE" if user_confirmed or token else "CONFIRM_MODAL")

    try:
        from brain.cognitive.watcher import get_cognitive_watcher
        get_cognitive_watcher().log("ACTION_GATE_CHECK", {
            "action_type": action_type,
            "proposed_level": proposed_level,
            "effective_level": eff,
            "verdict": verdict,
            "ctx_prov": int(ctx_p),
            "arg_prov": int(arg_p),
            "tainted": session_tainted,
        })
    except Exception:
        pass

    return eff, verdict


# Backward compatibility classes
ProvenanceActionGate = ActionGate


@dataclass
class RateTokenBucket:
    capacity: int = 10
    refill_rate_per_hour: float = 10.0
    tokens: float = 10.0
    last_update_h: float = 0.0

    def update(self, now_h: float) -> None:
        dt = max(0.0, now_h - self.last_update_h)
        self.tokens = min(float(self.capacity), self.tokens + dt * self.refill_rate_per_hour)
        self.last_update_h = now_h
