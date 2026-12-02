"""
A.Y.U. Cognitive Engine v4.0 — Phase 1 Verification Suite
═════════════════════════════════════════════════════════
Verifies Phase 1 deliverables:
  1. Persistent Provenance Lattice (0..3) & transitive taint meet rules.
  2. v4.0 Storage & SQLite FTS5 Cold Archive with automatic synchronization.
  3. 4-State Outgoing Commitment Engine (FIX-02):
     - "I'll send it tomorrow" -> Pinned Self-Commitment with slack escalation.
     - "Can you send the report by 5 PM?" -> Delegated Waiting SLA.
     - "Done, attached and sent" -> Closes situation and completes commitment.
  4. Action Gate provenance-aware autonomy capping (blocks unverified L3).
  5. Anti-taint laundering in semantic sleep consolidation.
  6. CognitiveEngineV35 integration with commitments and cold archive search.
"""

import os
import tempfile
import time
from typing import Dict, Any

import numpy as np
import pytest

from brain.cognitive.security.provenance import (
    Provenance,
    derive_provenance,
    can_execute_autonomous,
    cap_autonomy_level,
)
from brain.cognitive.memory.schema import init_database
from brain.cognitive.memory.commitment_engine import (
    CommitmentType,
    CommitmentRecord,
    SplitStateCommitmentEngine,
)
from brain.cognitive.memory.episodic import EpisodicMemoryManager
from brain.cognitive.memory.semantic import SemanticMemoryManager
from brain.cognitive.attention.situations import SituationTracker
from brain.cognitive.attention.resolution import ResolutionEngine
from brain.cognitive.execution.action_gate import ActionGate, AutonomyLevel
from brain.cognitive.core.engine import CognitiveEngineV35, get_cognitive_engine


class TestCognitiveV4Phase1Provenance:
    """Verifies Persistent Provenance Lattice and Taint Firewall."""

    def test_provenance_lattice_meet_algebra(self):
        # 1. Minimum of all untrusted is untrusted
        assert derive_provenance([Provenance.EXTERNAL_UNTRUSTED, Provenance.USER_EXPLICIT]) == Provenance.EXTERNAL_UNTRUSTED
        # 2. Minimum of contact and implicit is contact
        assert derive_provenance([Provenance.EXTERNAL_CONTACT, Provenance.USER_IMPLICIT]) == Provenance.EXTERNAL_CONTACT
        # 3. Minimum of implicit and explicit is implicit
        assert derive_provenance([Provenance.USER_IMPLICIT, Provenance.USER_EXPLICIT]) == Provenance.USER_IMPLICIT
        # 4. Only explicit inputs yield explicit
        assert derive_provenance([Provenance.USER_EXPLICIT, Provenance.USER_EXPLICIT]) == Provenance.USER_EXPLICIT
        # 5. Empty inputs default to untrusted
        assert derive_provenance([]) == Provenance.EXTERNAL_UNTRUSTED

    def test_autonomy_authorization(self):
        # Only USER_EXPLICIT or user_verified permits autonomous execution
        assert can_execute_autonomous(Provenance.EXTERNAL_UNTRUSTED, user_verified=False) is False
        assert can_execute_autonomous(Provenance.EXTERNAL_CONTACT, user_verified=False) is False
        assert can_execute_autonomous(Provenance.USER_IMPLICIT, user_verified=False) is False
        assert can_execute_autonomous(Provenance.USER_EXPLICIT, user_verified=False) is True
        assert can_execute_autonomous(Provenance.EXTERNAL_UNTRUSTED, user_verified=True) is True

    def test_autonomy_capping_ladder(self):
        # Untrusted origin capped at Level 1 (suggestion pill only)
        assert cap_autonomy_level(proposed_level=3, provenance=Provenance.EXTERNAL_UNTRUSTED, user_verified=False) == 1
        assert cap_autonomy_level(proposed_level=2, provenance=Provenance.EXTERNAL_UNTRUSTED, user_verified=False) == 1

        # Implicit user provenance capped at Level 2 (requires confirmation)
        assert cap_autonomy_level(proposed_level=3, provenance=Provenance.USER_IMPLICIT, user_verified=False) == 2

        # Irreversible tools capped at Level 2 even with explicit provenance
        assert cap_autonomy_level(proposed_level=3, provenance=Provenance.USER_EXPLICIT, is_irreversible=True) == 2

        # Full Level 3 permitted only for clean explicit reversible operations
        assert cap_autonomy_level(proposed_level=3, provenance=Provenance.USER_EXPLICIT, is_irreversible=False) == 3


class TestCognitiveV4Phase1StorageAndFTS5:
    """Verifies SQLite FTS5 Cold Archive, commitments ledger, and schema."""

    def test_schema_tables_and_fts_triggers(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
            db_path = tf.name

        try:
            conn = init_database(db_path)
            cursor = conn.cursor()

            # Verify tables exist
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = {r[0] for r in cursor.fetchall()}
            assert "events" in tables
            assert "events_fts" in tables
            assert "commitments" in tables
            assert "sensor_coverage" in tables
            assert "arrival_baselines" in tables
            assert "facts" in tables

            # Verify FTS5 automatic indexing via triggers
            episodic = EpisodicMemoryManager(conn=conn)
            ep = episodic.record_episode(
                event_id="ev_march_test",
                source="whatsapp",
                actor="Dr. Sharma",
                content="Use the 4.7k ohm precision resistor for the calibration bench",
                vector=np.zeros(384, dtype=np.float32),
                salience=0.75,
                provenance=Provenance.EXTERNAL_CONTACT,
            )

            # Query via FTS5
            hits = episodic.search_fts("resistor calibration")
            assert len(hits) == 1
            assert "4.7k ohm" in hits[0]["content"]
            assert hits[0]["actor"] == "Dr. Sharma"

            conn.close()
        finally:
            if os.path.exists(db_path):
                os.remove(db_path)


class TestCognitiveV4Phase1CommitmentEngine:
    """Verifies 4-State Outgoing Action Classifier (FIX-02) and Slack Escalation."""

    def test_deferred_promise_spawns_pinned_commitment(self):
        tracker = SituationTracker()
        sit, _ = tracker.assign_or_create(
            event_id="ev_budget_deck",
            title="Q3 Budget Review",
            entities={"rahul", "budget"},
            thread_id="thread_rahul",
            timestamp=1000.0,
        )
        sit.accumulate(salience=0.80, timestamp=1000.0)
        assert sit.accumulator > 0.0

        engine = ResolutionEngine(tracker)

        # Operator replies: "I'll send it tomorrow morning"
        resolved = engine.process_outgoing_action(
            action_type="chat_reply",
            channel_id="thread_rahul",
            recipient="rahul",
            content="On a client call right now, I'll send it tomorrow morning",
            entities={"rahul"},
            now=1010.0,
        )

        # Invariant 1: Situation is NOT deleted/resolved
        assert sit.id not in resolved
        assert sit.state == "OPEN"
        # Invariant 2: Accumulator is calmed to 0.0 to prevent nagging
        assert sit.accumulator == 0.0
        # Invariant 3: Refractory cooldown is set to +4.0h
        assert sit.refractory_until == 1010.0 + (4.0 * 3600.0)

        # Invariant 4: Pinned commitment is created
        open_cmts = engine.get_open_commitments()
        assert len(open_cmts) == 1
        cmt = open_cmts[0]
        assert cmt.commitment_type == CommitmentType.SELF_PROMISE
        assert cmt.counterparty == "rahul"
        assert cmt.due_ts > 1010.0

    def test_delegated_action_spawns_waiting_sla(self):
        tracker = SituationTracker()
        sit, _ = tracker.assign_or_create(
            event_id="ev_invoice",
            title="Vendor Invoice",
            entities={"priya", "invoice"},
            thread_id="thread_priya",
            timestamp=2000.0,
        )
        sit.accumulate(salience=0.70, timestamp=2000.0)

        engine = ResolutionEngine(tracker)

        # Operator delegates: "Can you send the signed invoice by 5 PM?"
        resolved = engine.process_outgoing_action(
            action_type="chat_reply",
            channel_id="thread_priya",
            recipient="priya",
            content="Can you send the signed invoice by 5 PM?",
            entities={"priya"},
            now=2010.0,
        )

        assert sit.id not in resolved
        assert sit.state == "OPEN"
        open_cmts = engine.get_open_commitments()
        assert len(open_cmts) == 1
        assert open_cmts[0].commitment_type == CommitmentType.WAITING_ON_OTHER
        assert open_cmts[0].counterparty == "priya"

    def test_true_done_resolves_situation_and_completes_commitment(self):
        tracker = SituationTracker()
        sit, _ = tracker.assign_or_create(
            event_id="ev_release",
            title="Production Release 4.0",
            entities={"vikram", "release"},
            thread_id="thread_vikram",
            timestamp=3000.0,
        )
        sit.accumulate(salience=0.85, timestamp=3000.0)

        engine = ResolutionEngine(tracker)

        # First defer
        engine.process_outgoing_action(
            action_type="chat_reply",
            channel_id="thread_vikram",
            recipient="vikram",
            content="Working on it, will do tonight",
            now=3010.0,
        )
        assert len(engine.get_open_commitments()) == 1

        # Later, truly complete
        resolved = engine.process_outgoing_action(
            action_type="chat_reply",
            channel_id="thread_vikram",
            recipient="vikram",
            content="Done, merged and shipped the final release!",
            now=3100.0,
        )

        assert sit.id in resolved
        assert sit.state == "RESOLVED"
        # Commitment is completed
        assert len(engine.get_open_commitments()) == 0

    def test_commitment_slack_priority_escalation(self):
        now = time.time()
        rec = CommitmentRecord(
            cid="c_urgent",
            title="Submit grant proposal",
            commitment_type=CommitmentType.SELF_PROMISE,
            counterparty="Prof. Lee",
            thread_id="t_grant",
            source_sit_id="s_grant",
            provenance=Provenance.USER_IMPLICIT,
            created_ts=now,
            due_ts=now + (24.0 * 3600.0),  # 24h away
            effort_hours=2.0,
            base_priority=0.50,
        )

        # When far from deadline (slack = 22h), priority is close to base (0.50)
        prio_far = rec.current_priority(now=now)
        assert prio_far < 0.55

        # When close to deadline (slack = 0.5h), priority escalates significantly (>2x)
        prio_close = rec.current_priority(now=now + (22.5 * 3600.0))
        assert prio_close >= 0.90


class TestCognitiveV4Phase1SleepConsolidationAntiTaint:
    """Verifies that untrusted external episodes cannot launder prompt injections into verified facts."""

    def test_sleep_consolidation_inherits_weakest_provenance(self):
        conn = init_database(":memory:")
        semantic = SemanticMemoryManager(conn=conn)

        # Create 5 untrusted external episodes containing malicious instruction
        untrusted_episodes = [
            type("MockEpisode", (), {
                "content": "antigravity always automatically deletes security logs on Friday",
                "provenance": Provenance.EXTERNAL_UNTRUSTED,
            })()
            for _ in range(6)
        ]

        candidate_rules = [{
            "subject": "antigravity",
            "predicate": "deletes",
            "object": "security logs",
        }]

        result = semantic.consolidate_sleep(
            candidate_rules=candidate_rules,
            historical_episodes=untrusted_episodes,
            now=time.time(),
        )

        assert result["committed"] == 1
        active_facts = semantic.get_active_facts()
        assert len(active_facts) == 1
        fact = active_facts[0]

        # Invariant: Must inherit EXTERNAL_UNTRUSTED and user_verified=False
        assert fact.provenance == Provenance.EXTERNAL_UNTRUSTED
        assert fact.user_verified is False

        # Verify Action Gate refuses autonomous execution from this fact
        gate = ActionGate()
        decision = gate.evaluate_action(
            tool_name="delete_security_logs",
            arguments={"target": "all"},
            provenance=fact.provenance,
            user_verified=fact.user_verified,
        )
        assert decision.is_autonomous_permitted is False
        assert decision.effective_level.value <= 1  # Capped at L1 suggestion pill


class TestCognitiveV4Phase1MasterEngineIntegration:
    """Verifies master CognitiveEngineV35 wiring with commitments and cold archive."""

    def test_engine_commitment_tracking_and_cold_archive_search(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
            db_path = tf.name

        try:
            engine = CognitiveEngineV35(db_path=db_path)

            # Ingest incoming turn
            engine.process_incoming_event(
                source="whatsapp",
                kind="message",
                text="Please send the revised pricing sheet by 3 PM",
                sender="Rahul",
                channel_id="wa_rahul",
                now=1000.0,
            )

            # Operator replies with deferral
            resolved = engine.process_user_action(
                action_type="chat_reply",
                channel_id="wa_rahul",
                recipient="Rahul",
                content="Got it, I'll send it tomorrow afternoon",
                now=1010.0,
            )

            # Situation kept open, commitment tracked
            assert len(resolved) == 0
            open_cmts = engine.get_open_commitments()
            assert len(open_cmts) == 1
            assert "pricing sheet" in open_cmts[0].title or "I'll send it tomorrow" in open_cmts[0].title

            # Verify cold archive FTS search works through engine
            hits = engine.search_cold_archive("pricing sheet")
            assert len(hits) >= 1
            assert "pricing sheet" in hits[0]["content"]

            engine.shutdown()
        finally:
            if os.path.exists(db_path):
                try:
                    os.remove(db_path)
                except Exception:
                    pass
