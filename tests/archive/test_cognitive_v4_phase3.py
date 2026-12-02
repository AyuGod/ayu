"""
A.Y.U. Cognitive Engine v4.0 — Phase 3 Verification Test Suite
══════════════════════════════════════════════════════════════
Verifies:
  1. Expectation Monitor & 168-Bin Session-Start Baselines (FIX-08):
     - Session start defined strictly as gap >= 30 minutes.
     - 168-bin (dow, hour) tracking.
     - Channel health suspension (FIX-01): Overdue SLA alerts suspended when channel is blind.
  2. Dual-Tier Memory Store (FIX-04):
     - Unpinned events evicted from in-RAM Hot Index (in_hot_index=0) after Ebbinghaus decay.
     - 100% of historical events preserved in Cold Archive with zero deletion; searchable via FTS5.
  3. Thread-Grounded Theory-of-Mind (FIX-09):
     - Dwell < 5s yields zero knowledge update.
     - Dwell >= 15s or interaction boosts K_f.
     - Suppression exemption: Critical items, open commitments, and deadlines <= 6h are NEVER suppressed.
  4. Pre-Filtered Vectorized Workspace (FIX-10):
     - Pre-filters to budget-feasible bitmasks before quadratic lateral inhibition.
  5. Receptivity-Conditioned Split-Head Feedback & Daily Uplift Review (FIX-06, FIX-07):
     - Fast dismiss under deep focus (R_soft < 0.40) penalizes timing only (y_rel = None).
     - Selects up to 5 borderline near-miss candidates for 2-Minute Review.
"""

import math
import sqlite3
import time
import pytest
import numpy as np

from brain.cognitive.core.engine import CognitiveEngineV3
from brain.cognitive.memory.schema import init_database
from brain.cognitive.memory.episodic import EpisodicMemoryManager
from brain.cognitive.memory.commitment_engine import (
    CommitmentType,
    CommitmentRecord,
    SplitStateCommitmentEngine,
)
from brain.cognitive.memory.tom import TheoryOfMindModel
from brain.cognitive.sensory.coverage import SensorCoverageMonitor, ChannelStatus
from brain.cognitive.attention.expectation_monitor import (
    ExpectationMonitor,
    OverdueExpectationAlert,
)
from brain.cognitive.arbitration.workspace import AttentionWorkspace, Proposal
from brain.cognitive.learning.feedback_router import route_feedback_labels
from brain.cognitive.learning.uplift_review import (
    select_daily_uplift_review_cards,
    UpliftReviewCard,
)


class TestCognitiveV4Phase3ExpectationMonitor:
    """Verifies Session-Start 168-bin Baselines and SLA Timers."""

    def test_session_start_detection_30min_gap(self):
        conn = init_database(":memory:")
        monitor = ExpectationMonitor(conn=conn)

        t0 = 100000.0  # arbitrary epoch timestamp
        # Message 1 -> New session start
        is_start1 = monitor.record_message_arrival("rahul", timestamp=t0, channel_id="whatsapp_mobile")
        assert is_start1 is True

        # Message 2 (5 mins later) -> Bursty chat continuation, NOT session start
        is_start2 = monitor.record_message_arrival("rahul", timestamp=t0 + 300.0)
        assert is_start2 is False

        # Message 3 (25 mins after msg 2) -> Still within 30 min window, NOT session start
        is_start3 = monitor.record_message_arrival("rahul", timestamp=t0 + 1800.0)
        assert is_start3 is False

        # Message 4 (35 mins after msg 3) -> Gap >= 30 mins, triggers NEW session start!
        is_start4 = monitor.record_message_arrival("rahul", timestamp=t0 + 1800.0 + 2100.0)
        assert is_start4 is True

    def test_overdue_commitments_and_channel_suspension(self):
        conn = init_database(":memory:")
        coverage = SensorCoverageMonitor(conn=conn, timeout_seconds=100.0)
        commits = SplitStateCommitmentEngine(conn=conn)
        monitor = ExpectationMonitor(conn=conn, commitment_engine=commits, coverage_monitor=coverage)

        t0 = 10000.0
        # Register a delegated commitment bound to contact "sneha" with primary channel whatsapp_mobile
        coverage.record_heartbeat("whatsapp_mobile", now=t0)
        monitor.record_message_arrival("sneha", timestamp=t0, channel_id="whatsapp_mobile")

        c = commits.create_commitment(
            title="Q3 Review Numbers",
            commitment_type=CommitmentType.WAITING_ON_OTHER,
            counterparty="sneha",
            due_offset_hours=1.0,
            effort_hours=0.5,
            now=t0,
        )

        # 1. Before due date and slack > 2h (slack = 1.0 - 0.5 = 0.5h <= 2h, so imminent alert triggers)
        alerts = monitor.check_overdue_expectations(now=t0)
        assert len(alerts) == 1
        assert alerts[0].commitment_id == c.id
        assert alerts[0].is_imminent is True
        assert alerts[0].exempt_from_tom_suppression is True

        # 2. When channel goes OFFLINE -> SLA alerts are SUSPENDED (FIX-01 guarantee)
        alerts_offline = monitor.check_overdue_expectations(now=t0 + 500.0)  # > 100s timeout
        assert len(alerts_offline) == 0

        # 3. Restoring channel brings back overdue alert
        coverage.record_heartbeat("whatsapp_mobile", now=t0 + 510.0)
        alerts_restored = monitor.check_overdue_expectations(now=t0 + 510.0)
        assert len(alerts_restored) == 1


class TestCognitiveV4Phase3DualTierMemory:
    """Verifies Cold Archive Zero-Decay and Hot RAM Index Eviction (FIX-04)."""

    def test_cold_archive_zero_decay_and_hot_eviction(self):
        conn = init_database(":memory:")
        episodic = EpisodicMemoryManager(conn=conn, initial_stability_hours=24.0)

        t0 = 1000.0
        # Create 5 unpinned routine events
        for i in range(5):
            episodic.record_episode(
                event_id=f"ev_routine_{i}",
                source="slack",
                actor="colleague",
                content=f"Sprint planning item {i} regarding database schema",
                vector=np.zeros(384, dtype=np.float32),
                salience=0.40,
                now=t0,
            )

        # Create 1 high-importance pinned event
        episodic.record_episode(
            event_id="ev_pinned_01",
            source="slack",
            actor="boss",
            content="Critical decision on vendor contract signoff",
            vector=np.zeros(384, dtype=np.float32),
            salience=0.95,
            pinned=True,
            now=t0,
        )

        assert len(episodic._cache) == 6

        # Advance virtual clock by 60 days (1440 hours) -> Routine items decay below 0.02
        t_future = t0 + (60 * 86400.0)
        evicted = episodic.run_hot_index_eviction(now=t_future)
        assert evicted == 5  # Exactly 5 routine items evicted from hot cache

        # Pinned item remains in Hot RAM cache
        assert len(episodic._cache) == 1
        assert "ev_pinned_01" in episodic._cache

        # Crucial Invariant: Cold Archive retained 100% of historical events!
        # Retrospective query finds the evicted events via Cold Archive FTS
        res = episodic.search_fts("Sprint planning item", limit=10)
        assert len(res) == 5
        res_pinned = episodic.search_fts("vendor contract signoff", limit=10)
        assert len(res_pinned) == 1


class TestCognitiveV4Phase3ThreadGroundedToM:
    """Verifies Thread-Grounded Exposure and Suppression Exemptions (FIX-09)."""

    def test_dwell_under_5s_no_knowledge_update(self):
        conn = init_database(":memory:")
        tom = TheoryOfMindModel(conn=conn)

        t0 = 1000.0
        # User glances for only 3 seconds without interacting
        k_val = tom.observe_thread_dwell("thread_slack_01", dwell_seconds=3.0, had_interaction=False, now=t0)
        assert k_val == 0.0
        assert tom.get_knowledge("thread_slack_01", now=t0) == 0.0

    def test_dwell_over_5s_and_interaction(self):
        conn = init_database(":memory:")
        tom = TheoryOfMindModel(conn=conn)

        t0 = 1000.0
        # Active dwell for 20 seconds with interaction
        k_val = tom.observe_thread_dwell("thread_slack_01", dwell_seconds=20.0, had_interaction=True, now=t0)
        assert k_val > 0.50

    def test_suppression_exemptions_for_critical_and_commitments(self):
        conn = init_database(":memory:")
        tom = TheoryOfMindModel(conn=conn)
        t0 = 1000.0

        # Mark user knowledge as high (0.95)
        tom.observe_user_action("task_budget", now=t0)
        assert tom.get_knowledge("task_budget", now=t0) >= 0.80

        # 1. Routine informational item -> SUPPRESSED
        mode_routine = tom.evaluate_proposal_delivery_mode(
            "task_budget",
            is_critical=False,
            has_open_commitment=False,
            hours_to_deadline=24.0,
            now=t0,
        )
        assert mode_routine == "SUPPRESS_REDUNDANT"
        assert tom.should_suppress("task_budget", is_critical=False, has_open_commitment=False, hours_to_deadline=24.0, now=t0) is True

        # 2. Critical item -> NEVER suppressed
        mode_crit = tom.evaluate_proposal_delivery_mode("task_budget", is_critical=True, now=t0)
        assert mode_crit != "SUPPRESS_REDUNDANT"
        assert tom.should_suppress("task_budget", is_critical=True, now=t0) is False

        # 3. Open commitment -> NEVER suppressed
        mode_comm = tom.evaluate_proposal_delivery_mode("task_budget", has_open_commitment=True, now=t0)
        assert mode_comm != "SUPPRESS_REDUNDANT"
        assert tom.should_suppress("task_budget", has_open_commitment=True, now=t0) is False

        # 4. Imminent deadline (<= 6.0h) -> NEVER suppressed
        mode_deadline = tom.evaluate_proposal_delivery_mode("task_budget", hours_to_deadline=4.0, now=t0)
        assert mode_deadline != "SUPPRESS_REDUNDANT"
        assert tom.should_suppress("task_budget", hours_to_deadline=4.0, now=t0) is False


class TestCognitiveV4Phase3PreFilteredWorkspace:
    """Verifies Pre-Filtered Submodular Knapsack Attention Workspace (FIX-10)."""

    def test_prefiltered_workspace_knapsack(self):
        ws = AttentionWorkspace(gamma_inhibition=0.50)

        # Submit 4 proposals with differing priorities and redundant pairs
        v_a = np.array([1.0, 0.0, 0.0], dtype=np.float32)
        v_b = np.array([0.95, 0.05, 0.0], dtype=np.float32)  # High semantic overlap with v_a
        v_c = np.array([0.0, 1.0, 0.0], dtype=np.float32)   # Orthogonal

        ws.submit_proposal(Proposal(id="p1", situation_id="s1", title="Proposal 1", content="Topic A", priority=0.85, cost=1.0, vector=v_a))
        ws.submit_proposal(Proposal(id="p2", situation_id="s1", title="Proposal 2", content="Topic A duplicate", priority=0.80, cost=1.0, vector=v_b))
        ws.submit_proposal(Proposal(id="p3", situation_id="s2", title="Proposal 3", content="Topic B novel", priority=0.75, cost=1.0, vector=v_c))

        # Solve with budget = 2.0
        selected, digest = ws.solve(budget=2.0)

        # Selected should prefer p1 and p3 over (p1 and p2) due to lateral inhibition penalty!
        selected_ids = {p.id for p in selected}
        assert "p1" in selected_ids
        assert "p3" in selected_ids
        assert "p2" not in selected_ids


class TestCognitiveV4Phase3FeedbackAndUpliftReview:
    """Verifies Unconfounded Split Feedback and 2-Minute Daily Uplift Review (FIX-06, FIX-07)."""

    def test_unconfounded_fast_dismissal_routing(self):
        # 1. Fast dismissal while in deep focus (R_soft < 0.40) -> Content relevance is unobserved!
        y_rel_focus, y_time_focus, w_focus = route_feedback_labels("DISMISS_FAST", r_soft_at_delivery=0.25)
        assert y_rel_focus is None   # Salience model is NOT penalized for bad timing
        assert y_time_focus == 0.0   # Timing model IS penalized
        assert w_focus > 0.0

        # 2. Fast dismissal while receptive (R_soft = 0.85) -> Content relevance is penalized
        y_rel_rec, y_time_rec, w_rec = route_feedback_labels("DISMISS_FAST", r_soft_at_delivery=0.85)
        assert y_rel_rec == 0.0
        assert y_time_rec == 0.2

        # 3. User acted -> Both content and timing positive
        y_rel_act, y_time_act, _ = route_feedback_labels("ACTED", r_soft_at_delivery=0.50)
        assert y_rel_act == 1.0
        assert y_time_act == 1.0

    def test_daily_uplift_review_selection(self):
        theta_eff = 0.70
        candidates = [
            {"id": "c1", "title": "Sub-threshold 1", "salience": 0.65, "content": "Near miss 1"},  # in [0.595, 0.70)
            {"id": "c2", "title": "Noise", "salience": 0.20, "content": "Too low"},                # out (< 0.595)
            {"id": "c3", "title": "Sub-threshold 2", "salience": 0.68, "content": "Near miss 2"},  # in [0.595, 0.70)
            {"id": "c4", "title": "Fired", "salience": 0.85, "content": "Already fired"},          # out (>= 0.70)
        ]

        cards = select_daily_uplift_review_cards(candidates, theta_eff=theta_eff, max_cards=5)
        assert len(cards) == 2
        # Sorted descending: c3 (0.68) before c1 (0.65)
        assert cards[0].item_id == "c3"
        assert cards[1].item_id == "c1"


class TestCognitiveV4Phase3MasterEngineIntegration:
    """Verifies Master CognitiveEngineV3 wiring for Phase 3 capabilities."""

    def test_engine_phase3_integration(self):
        engine = CognitiveEngineV3(shadow_mode_active=False)
        t0 = 20000.0

        # 1. Thread Dwell Tracking (FIX-09)
        k_val = engine.record_thread_dwell("thread_dev_01", dwell_seconds=25.0, had_interaction=True, now=t0)
        assert k_val > 0.50

        # 2. Commitment Creation & Overdue Expectation Monitor (FIX-08)
        engine.record_sensor_heartbeat("slack_desktop", now=t0)
        c = engine.create_commitment(
            title="Deploy Staging Fix",
            commitment_type=CommitmentType.SELF_PROMISE,
            due_offset_hours=1.0,
            now=t0,
        )
        assert c is not None

        alerts = engine.check_overdue_expectations(now=t0)
        assert len(alerts) >= 1
        assert any(a.commitment_id == c.id for a in alerts)

        # 3. Receptivity-conditioned Feedback Routing (FIX-07)
        y_rel, y_time, _ = engine.route_feedback("DISMISS_FAST", r_soft_at_delivery=0.20)
        assert y_rel is None
        assert y_time == 0.0

        # 4. Near-miss event capture and 2-Minute Daily Review (FIX-06)
        engine.process_incoming_event(
            source="slack",
            kind="chat",
            text="Non-urgent team notes for upcoming sprint sync",
            sender="jordan",
            user_idle_seconds=0.5,
            now=t0,
        )
        cards = engine.get_daily_uplift_review()
        assert isinstance(cards, list)

        # 5. Dual-Tier Hot Index Eviction (FIX-04)
        evicted = engine.run_hot_index_eviction(now=t0 + 2000000.0)
        assert isinstance(evicted, int)
