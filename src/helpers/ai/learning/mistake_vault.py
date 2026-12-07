"""
src/helpers/ai/learning/mistake_vault.py
═══════════════════════════════════════════════════════════════════════════════
Persistent Vaccine & Failure Vault for A.Y.U. Cognitive Doubts & Learning.
Interacts with src/helpers/ai/learning/.db/learning.db.

Features:
- Instant sub-millisecond alias & entity lookups.
- Dynamic alias promotion with usage counters and decay prevention.
- Structured incident post-mortem recording.
- Rule queries for pre-flight invariant enforcement.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from helpers.ai.learning.db import LearningDBManager

logger = logging.getLogger("AYU.Helpers.AI.Learning.MistakeVault")

# Module-level pointer to the most recently applied alias in the live conversation
_LAST_APPLIED_ALIAS: ResolvedEntity | None = None
LAST_APPLIED_ALIAS: str | None = None


@dataclass
class ResolvedEntity:
    canonical_value: str
    entity_type: str
    confidence: float
    source: str
    raw_alias: str
    usage_count: int
    alias_id: int | None = None
    trust_tier: str = "PROVISIONAL"  # "USER_VERIFIED" | "PROVISIONAL" | "REVOKED"
    success_count: int = 0
    penalty_count: int = 0


@dataclass
class FailureIncident:
    failure_id: str
    timestamp: float
    trigger_intent: str
    faulty_target: str
    error_type: str
    actual_target: str | None
    root_cause: str | None
    resolved_via: str


class MistakeVault:
    """High-speed data access layer for learned aliases, mistakes, and rules."""

    def __init__(self, db_manager: LearningDBManager | None = None):
        self.db = db_manager or LearningDBManager.get_instance()

    # ── Contextual Telemetry for Last Applied Alias ──────────────────────────

    @classmethod
    def get_last_applied_alias(cls) -> ResolvedEntity | None:
        """Returns the most recently applied alias from live conversational memory."""
        return _LAST_APPLIED_ALIAS

    @classmethod
    def clear_last_applied_alias(cls) -> None:
        """Clears the reference after resolution or revocation."""
        global _LAST_APPLIED_ALIAS, LAST_APPLIED_ALIAS
        _LAST_APPLIED_ALIAS = None
        LAST_APPLIED_ALIAS = None

    # ── Canonical Entities & Aliases ──────────────────────────────────────────

    def lookup_alias(
        self,
        raw_alias: str,
        entity_type: str | None = None,
        user_utterance: str | None = None,
    ) -> ResolvedEntity | None:
        """
        Fast (< 1ms) lookup for known aliases with adaptive scoring and quarantine checks.
        Filters out REVOKED aliases or aliases whose confidence decayed below DOUBT threshold.
        Also validates against user_utterance for intent contrast bypass (e.g. lowercase vs uppercase).
        """
        global _LAST_APPLIED_ALIAS, LAST_APPLIED_ALIAS

        clean = (raw_alias or "").strip()
        if not clean:
            return None

        conn = self.db.get_connection()
        query = """
            SELECT
                ce.canonical_value,
                ce.entity_type,
                ea.confidence,
                ea.source,
                ea.raw_alias,
                ea.usage_count,
                ea.alias_id,
                ea.trust_tier,
                ea.success_count,
                ea.penalty_count
            FROM entity_aliases ea
            JOIN canonical_entities ce ON ea.entity_id = ce.entity_id
            WHERE ea.raw_alias = ? COLLATE NOCASE
        """
        params: list[Any] = [clean]
        if entity_type:
            query += " AND ce.entity_type = ?"
            params.append(entity_type)

        query += " ORDER BY ea.confidence DESC, ea.usage_count DESC LIMIT 1"

        row = conn.execute(query, params).fetchone()
        if row:
            alias_id = row["alias_id"]
            trust_tier = row["trust_tier"] if "trust_tier" in row.keys() else "PROVISIONAL"
            base_conf = float(row["confidence"])
            success_count = int(row["success_count"]) if "success_count" in row.keys() else 0
            penalty_count = int(row["penalty_count"]) if "penalty_count" in row.keys() else 0

            # 1. Immune Quarantine: Revoked aliases are completely ignored
            if trust_tier == "REVOKED":
                logger.debug("[MistakeVault] Ignored REVOKED alias '%s'", clean)
                return None

            # 2. Intent Contrast Bypass: Suppress alias if user explicitly requests divergent casing or exclusion
            if user_utterance:
                u_low = user_utterance.lower()
                canon_val = row["canonical_value"]
                canon_name = Path(canon_val).name
                has_lowercase_directive = any(term in u_low for term in ("lower", "small", "chota", "choti", "exact"))
                if has_lowercase_directive and (
                    canon_name.isupper() or any(c.isupper() for c in canon_name) or "." in canon_name
                ):
                    logger.info(
                        "[MistakeVault] Intent contrast bypass: suppressed '%s' -> '%s' due to explicit case/structural directive",
                        clean,
                        canon_val,
                    )
                    return None
                if any(term in u_low for term in ("not ", "nahi", "except", "only")):
                    if canon_name.lower() in u_low or canon_val.lower() in u_low:
                        logger.info(
                            "[MistakeVault] Intent contrast bypass: user explicitly negated '%s'",
                            canon_name,
                        )
                        return None

            # 3. Adaptive Scoring: Penalized provisional aliases decay in confidence
            effective_conf = base_conf * ((success_count + 1) / (success_count + (3 * penalty_count) + 1))
            if effective_conf < 0.45:
                logger.debug(
                    "[MistakeVault] Alias '%s' suppressed due to penalty decay (eff_conf=%.2f < 0.45)",
                    clean,
                    effective_conf,
                )
                return None

            # Increment usage count
            try:
                conn.execute(
                    "UPDATE entity_aliases SET usage_count = usage_count + 1, last_used_at = CURRENT_TIMESTAMP WHERE alias_id = ?",
                    (alias_id,),
                )
                conn.commit()
            except Exception as e:
                logger.debug("[MistakeVault] Could not update usage count: %s", e)

            resolved = ResolvedEntity(
                canonical_value=row["canonical_value"],
                entity_type=row["entity_type"],
                confidence=effective_conf,
                source=row["source"],
                raw_alias=row["raw_alias"],
                usage_count=int(row["usage_count"]) + 1,
                alias_id=alias_id,
                trust_tier=trust_tier,
                success_count=success_count,
                penalty_count=penalty_count,
            )

            # Record as last applied alias for live negative feedback loop
            _LAST_APPLIED_ALIAS = resolved
            LAST_APPLIED_ALIAS = resolved.raw_alias
            return resolved

        return None

    def penalize_alias(
        self,
        raw_alias: str | None = None,
        alias_id: int | None = None,
        reason: str = "",
    ) -> bool:
        """
        Applies a penalty to an alias. If provisional or repeatedly penalized,
        auto-revokes the alias from active service.
        """
        conn = self.db.get_connection()
        row = None
        if alias_id:
            row = conn.execute("SELECT * FROM entity_aliases WHERE alias_id = ?", (alias_id,)).fetchone()
        elif raw_alias:
            row = conn.execute(
                "SELECT * FROM entity_aliases WHERE raw_alias = ? COLLATE NOCASE",
                (raw_alias.strip(),),
            ).fetchone()

        if not row:
            return False

        t_alias_id = row["alias_id"]
        t_raw = row["raw_alias"]
        trust_tier = row["trust_tier"] if "trust_tier" in row.keys() else "PROVISIONAL"
        penalties = (int(row["penalty_count"]) if "penalty_count" in row.keys() else 0) + 1

        # Auto-Revocation: Provisional alias with any penalty is immediately revoked
        should_revoke = (trust_tier == "PROVISIONAL") or (penalties >= 2)
        new_tier = "REVOKED" if should_revoke else trust_tier
        new_conf = 0.0 if should_revoke else float(row["confidence"]) * 0.5

        with self.db.cursor() as cur:
            cur.execute(
                """
                UPDATE entity_aliases
                SET penalty_count = ?,
                    confidence = ?,
                    trust_tier = ?,
                    last_penalized_at = CURRENT_TIMESTAMP
                WHERE alias_id = ?
                """,
                (penalties, new_conf, new_tier, t_alias_id),
            )

        logger.warning(
            "[MistakeVault:Revocation] Penalized alias '%s' (penalties=%d, tier=%s, reason: %s)",
            t_raw,
            penalties,
            new_tier,
            reason,
        )
        return True

    def reward_alias(
        self,
        raw_alias: str | None = None,
        alias_id: int | None = None,
    ) -> bool:
        """
        Rewards an alias upon successful user turn. Graduates provisional aliases to
        USER_VERIFIED once 3 successful consecutive uses are recorded without penalty.
        """
        conn = self.db.get_connection()
        row = None
        if alias_id:
            row = conn.execute("SELECT * FROM entity_aliases WHERE alias_id = ?", (alias_id,)).fetchone()
        elif raw_alias:
            row = conn.execute(
                "SELECT * FROM entity_aliases WHERE raw_alias = ? COLLATE NOCASE",
                (raw_alias.strip(),),
            ).fetchone()

        if not row:
            return False

        t_alias_id = row["alias_id"]
        trust_tier = row["trust_tier"] if "trust_tier" in row.keys() else "PROVISIONAL"
        successes = (int(row["success_count"]) if "success_count" in row.keys() else 0) + 1
        penalties = int(row["penalty_count"]) if "penalty_count" in row.keys() else 0

        # Graduate to USER_VERIFIED after 3 successes with 0 penalties
        graduated = trust_tier == "PROVISIONAL" and successes >= 3 and penalties == 0
        new_tier = "USER_VERIFIED" if graduated else trust_tier
        new_conf = 1.0 if graduated else float(row["confidence"])

        with self.db.cursor() as cur:
            cur.execute(
                """
                UPDATE entity_aliases
                SET success_count = ?,
                    confidence = ?,
                    trust_tier = ?
                WHERE alias_id = ?
                """,
                (successes, new_conf, new_tier, t_alias_id),
            )

        if graduated:
            logger.info("[MistakeVault] Graduated provisional alias '%s' -> USER_VERIFIED", row["raw_alias"])
        return True

    def register_canonical_entity(
        self,
        canonical_value: str,
        entity_type: str,
        description: str = "",
        entity_id: str | None = None,
    ) -> str:
        """Registers a canonical ground-truth entity."""
        eid = entity_id or f"{entity_type.lower()}:{canonical_value.lower()}"
        with self.db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO canonical_entities (entity_id, canonical_value, entity_type, description, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(entity_id) DO UPDATE SET
                    canonical_value = excluded.canonical_value,
                    description = excluded.description,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (eid, canonical_value, entity_type, description),
            )
        return eid

    def record_alias(
        self,
        raw_alias: str,
        canonical_value: str,
        entity_type: str,
        source: str = "AUTONOMOUS_GROUNDING",
        confidence: float = 1.0,
        description: str = "",
        trust_tier: str | None = None,
    ) -> None:
        """
        Binds a raw/phonetic alias to a canonical entity in the database.
        Enforces Trust-Tier Invariants:
        - Human-verified sources ('POST_MORTEM', 'USER_CONFIRMED') get USER_VERIFIED (conf=1.0).
        - Heuristic sources ('AUTONOMOUS_GROUNDING') are capped at PROVISIONAL (conf <= 0.80).
        """
        clean_alias = (raw_alias or "").strip()
        if not clean_alias or not canonical_value:
            return

        if trust_tier:
            final_tier = trust_tier
        elif source in ("POST_MORTEM", "USER_CONFIRMED", "USER_CLARIFIED", "USER_SPECIFIED", "MANUAL"):
            final_tier = "USER_VERIFIED"
        else:
            final_tier = "PROVISIONAL"

        final_conf = confidence
        if final_tier == "PROVISIONAL":
            final_conf = min(confidence, 0.80)

        eid = self.register_canonical_entity(
            canonical_value=canonical_value,
            entity_type=entity_type,
            description=description,
        )

        with self.db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO entity_aliases (entity_id, raw_alias, confidence, source, trust_tier, usage_count, success_count, penalty_count, last_used_at)
                VALUES (?, ?, ?, ?, ?, 1, 0, 0, CURRENT_TIMESTAMP)
                ON CONFLICT(raw_alias, entity_id) DO UPDATE SET
                    confidence = MAX(confidence, excluded.confidence),
                    source = excluded.source,
                    trust_tier = CASE
                        WHEN excluded.trust_tier = 'USER_VERIFIED' THEN 'USER_VERIFIED'
                        ELSE trust_tier
                    END,
                    usage_count = usage_count + 1,
                    last_used_at = CURRENT_TIMESTAMP
                """,
                (eid, clean_alias, final_conf, source, final_tier),
            )
        logger.info(
            "[MistakeVault] Vaccinated alias: '%s' -> '%s' (type=%s, conf=%.2f, tier=%s, src=%s)",
            clean_alias,
            canonical_value,
            entity_type,
            final_conf,
            final_tier,
            source,
        )

    # ── Failures & Post-Mortem Logging ────────────────────────────────────────

    def record_failure(
        self,
        trigger_intent: str,
        faulty_target: str,
        error_type: str,
        actual_target: str | None = None,
        root_cause: str | None = None,
        resolved_via: str = "AUTONOMOUS_WALK",
    ) -> str:
        """Logs a failure incident for retrospective analysis and rule generation."""
        fid = f"F-{uuid.uuid4().hex[:8].upper()}"
        now = time.time()
        with self.db.cursor() as cur:
            cur.execute(
                """
                INSERT INTO learning_failures
                (failure_id, timestamp, trigger_intent, faulty_target, error_type, actual_target, root_cause, resolved_via)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (fid, now, trigger_intent, faulty_target, error_type, actual_target, root_cause, resolved_via),
            )
        logger.info("[MistakeVault] Recorded failure incident %s (target='%s', err=%s)", fid, faulty_target, error_type)
        return fid

    def get_recent_failures(self, limit: int = 10) -> list[FailureIncident]:
        """Retrieves recent failure records."""
        conn = self.db.get_connection()
        rows = conn.execute(
            """
            SELECT failure_id, timestamp, trigger_intent, faulty_target, error_type, actual_target, root_cause, resolved_via
            FROM learning_failures ORDER BY timestamp DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [
            FailureIncident(
                failure_id=r["failure_id"],
                timestamp=float(r["timestamp"]),
                trigger_intent=r["trigger_intent"],
                faulty_target=r["faulty_target"],
                error_type=r["error_type"],
                actual_target=r["actual_target"],
                root_cause=r["root_cause"],
                resolved_via=r["resolved_via"],
            )
            for r in rows
        ]

    # ── Dynamic Rules ─────────────────────────────────────────────────────────

    def add_rule(
        self,
        rule_type: str,
        match_pattern: str,
        action_payload: dict[str, Any],
        rule_id: str | None = None,
    ) -> str:
        """Registers a dynamic preventive guard rule."""
        rid = rule_id or f"R-{uuid.uuid4().hex[:8].upper()}"
        payload_str = json.dumps(action_payload)
        with self.db.cursor() as cur:
            cur.execute(
                """
                INSERT OR REPLACE INTO learning_rules (rule_id, rule_type, match_pattern, action_payload, active)
                VALUES (?, ?, ?, ?, 1)
                """,
                (rid, rule_type, match_pattern, payload_str),
            )
        logger.info("[MistakeVault] Added rule %s (%s: %s)", rid, rule_type, match_pattern)
        return rid

    def get_active_rules(self, rule_type: str | None = None) -> list[dict[str, Any]]:
        """Returns active dynamic rules."""
        conn = self.db.get_connection()
        query = "SELECT rule_id, rule_type, match_pattern, action_payload FROM learning_rules WHERE active = 1"
        params: list[Any] = []
        if rule_type:
            query += " AND rule_type = ?"
            params.append(rule_type)

        rows = conn.execute(query, params).fetchall()
        rules = []
        for r in rows:
            try:
                payload = json.loads(r["action_payload"])
            except Exception:
                payload = {}
            rules.append({
                "rule_id": r["rule_id"],
                "rule_type": r["rule_type"],
                "match_pattern": r["match_pattern"],
                "payload": payload,
            })
        return rules


__all__ = [
    "FailureIncident",
    "LAST_APPLIED_ALIAS",
    "MistakeVault",
    "ResolvedEntity",
]
