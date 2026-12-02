"""
A.Y.U. Cognitive Engine v4.0 — Phase 2 Verification Test Suite
══════════════════════════════════════════════════════════════
Verifies:
  1. Sensor Coverage Monitor (FIX-01): ONLINE, OFFLINE, DEGRADED, MDM_BLOCKED contracts & persistence.
  2. Mobile Companion Bridge (FIX-01): Envelope parsing, heartbeat sync, and mobile action dispatch.
  3. Dual-Path Salience Engine (FIX-05):
     - Path A: Bilinear (U * D) circadian-urgency interaction.
     - Path B: Unknown-Sender Emergency Quarantine Rescue (rate-limited 1 per 4h) & spam rejection.
  4. Situational Accumulator Refractory Bypass (FIX-05):
     - Routine events blocked during refractory cooldown.
     - Direct high salience (>= 0.75) or sharp escalation (delta >= 0.35) bypasses refractory.
     - Directedness factor (DM=1.0 vs Group=0.40) and noise floor (s_floor=0.15).
  5. Master Engine End-to-End Integration:
     - Companion mobile notification -> mobile reply auto-resolves situation.
     - Unknown-sender emergency routes to QUARANTINED_URGENT_HUD with approval required.
"""

import math
import sqlite3
import time
import pytest

from brain.cognitive.core.engine import CognitiveEngineV3
from brain.cognitive.memory.schema import init_database
from brain.cognitive.sensory.coverage import (
    SensorCoverageMonitor,
    ChannelStatus,
    ChannelCoverageRecord,
)
from brain.cognitive.sensory.phone_bridge import (
    PhoneBridge,
    MobileNotificationEnvelope,
)
from brain.cognitive.attention.salience import (
    BoundedTrustSalienceEngine,
    SalienceResult,
)
from brain.cognitive.attention.situations import Situation, SituationTracker


class TestCognitiveV4Phase2SensorCoverage:
    """Verifies Sensor Coverage Monitor states and lifecycle."""

    def test_heartbeat_recording_and_timeout(self):
        conn = init_database(":memory:")
        monitor = SensorCoverageMonitor(conn=conn, timeout_seconds=100.0)

        t0 = 1000.0
        monitor.record_heartbeat("whatsapp_mobile", now=t0)

        # 50 seconds later -> still online
        assert monitor.is_channel_monitored("whatsapp_mobile", now=t0 + 50.0) is True
        assert monitor.get_status("whatsapp_mobile", now=t0 + 50.0) == ChannelStatus.ONLINE

        # 150 seconds later (> 100s timeout) -> OFFLINE
        assert monitor.is_channel_monitored("whatsapp_mobile", now=t0 + 150.0) is False
        assert monitor.get_status("whatsapp_mobile", now=t0 + 150.0) == ChannelStatus.OFFLINE

        # New heartbeat revives channel to ONLINE
        monitor.record_heartbeat("whatsapp_mobile", now=t0 + 160.0)
        assert monitor.is_channel_monitored("whatsapp_mobile", now=t0 + 160.0) is True
        assert monitor.get_status("whatsapp_mobile", now=t0 + 160.0) == ChannelStatus.ONLINE

    def test_degraded_and_mdm_blocked_states(self):
        conn = init_database(":memory:")
        monitor = SensorCoverageMonitor(conn=conn, timeout_seconds=100.0)

        t0 = 1000.0
        # 1. DEGRADED status (redacted notifications)
        monitor.mark_degraded("slack_desktop", now=t0, detail="Lockscreen redacted")
        assert monitor.get_status("slack_desktop", now=t0) == ChannelStatus.DEGRADED
        assert monitor.is_channel_monitored("slack_desktop", now=t0) is False

        # 2. MDM_BLOCKED status (enterprise restriction)
        monitor.mark_mdm_blocked("teams_enterprise", now=t0, detail="MDM enterprise policy")
        assert monitor.get_status("teams_enterprise", now=t0) == ChannelStatus.MDM_BLOCKED
        assert monitor.is_channel_monitored("teams_enterprise", now=t0) is False

        # Even if a heartbeat arrives, MDM_BLOCKED channel stays blocked
        monitor.record_heartbeat("teams_enterprise", now=t0 + 10.0)
        assert monitor.get_status("teams_enterprise", now=t0 + 10.0) == ChannelStatus.MDM_BLOCKED

    def test_database_persistence_across_restarts(self):
        conn = init_database(":memory:")
        mon1 = SensorCoverageMonitor(conn=conn)
        mon1.record_heartbeat("email_imap", now=500.0, detail="Desktop client")
        mon1.mark_mdm_blocked("corp_slack", now=500.0)

        # Create second monitor on same DB connection (simulating restart)
        mon2 = SensorCoverageMonitor(conn=conn)
        assert mon2.get_status("email_imap", now=510.0) == ChannelStatus.ONLINE
        assert mon2.get_status("corp_slack", now=510.0) == ChannelStatus.MDM_BLOCKED


class TestCognitiveV4Phase2PhoneBridge:
    """Verifies Android Companion Phone Bridge and action synchronization."""

    def test_phone_bridge_heartbeat_sync(self):
        conn = init_database(":memory:")
        monitor = SensorCoverageMonitor(conn=conn, timeout_seconds=60.0)
        bridge = PhoneBridge(coverage_monitor=monitor)

        t0 = 1000.0
        # Regular notification updates heartbeat on resolved channel ID
        env = bridge.ingest_envelope(
            {
                "app_pkg": "com.whatsapp",
                "sender_title": "Aarav",
                "text_body": "Meeting in 10 mins",
                "thread_key": "wa_aarav_01",
                "ts": t0,
            },
            now=t0,
        )
        assert env.sender_title == "Aarav"
        assert bridge.resolve_channel_id("com.whatsapp") == "whatsapp_mobile"
        assert monitor.get_status("whatsapp_mobile", now=t0) == ChannelStatus.ONLINE

        # Redacted notification marks channel DEGRADED
        bridge.ingest_envelope(
            {
                "app_pkg": "org.telegram.messenger",
                "sender_title": "Telegram",
                "text_body": "1 new message",
                "is_redacted": True,
                "ts": t0 + 5.0,
            },
            now=t0 + 5.0,
        )
        assert monitor.get_status("telegram_mobile", now=t0 + 5.0) == ChannelStatus.DEGRADED

    def test_phone_bridge_action_callbacks(self):
        bridge = PhoneBridge()
        received_actions = []

        bridge.register_action_callback(lambda env: received_actions.append(env))

        # 1. Ingress notification -> action callback NOT called
        bridge.ingest_envelope({
            "app_pkg": "com.whatsapp",
            "sender_title": "Client",
            "text_body": "Can you share the deck?",
            "action_taken": "POSTED",
        })
        assert len(received_actions) == 0

        # 2. User replied on mobile -> action callback triggered
        bridge.ingest_envelope({
            "app_pkg": "com.whatsapp",
            "sender_title": "Client",
            "text_body": "Shared via Drive",
            "action_taken": "MOBILE_REPLIED",
        })
        assert len(received_actions) == 1
        assert received_actions[0].action_taken == "MOBILE_REPLIED"

        # 3. User dismissed on mobile -> action callback triggered
        bridge.ingest_envelope({
            "app_pkg": "com.whatsapp",
            "sender_title": "Client",
            "action_taken": "MOBILE_DISMISSED",
        })
        assert len(received_actions) == 2
        assert received_actions[1].action_taken == "MOBILE_DISMISSED"


class TestCognitiveV4Phase2DualPathSalience:
    """Verifies Dual-Path Salience Engine (Path A bilinear + Path B Quarantine Rescue)."""

    def test_bilinear_circadian_urgency_interaction(self):
        engine = BoundedTrustSalienceEngine()

        # Compare high urgency alone vs high urgency + circadian deviation
        f_day = {"U": 0.90, "D": 0.0, "N": 0.5, "E": 0.1, "G": 0.5, "R_goal": 0.0}
        f_night = {"U": 0.90, "D": 0.85, "N": 0.5, "E": 0.1, "G": 0.5, "R_goal": 0.0}

        res_day = engine.evaluate_salience(f_day, source_trust=0.50)
        res_night = engine.evaluate_salience(f_night, source_trust=0.50)

        # Bilinear interaction w_UD * (U * D) boosts nocturnal urgent events
        assert res_night.p_content > res_day.p_content
        assert res_night.salience > res_day.salience

    def test_path_b_quarantine_emergency_rescue(self):
        engine = BoundedTrustSalienceEngine()
        t0 = 10000.0

        # High urgency, high info density, low spam, but unknown sender (S = 0.05)
        features = {
            "U": 0.95,
            "G": 0.85,
            "p_spam": 0.02,
            "N": 0.90,
            "E": 0.60,
            "D": 0.0,
            "Stakes": 0.0,
        }

        # First emergency rescues to QUARANTINED_URGENT_HUD
        res1 = engine.evaluate_salience(features, source_trust=0.05, now=t0)
        assert res1.is_quarantine_emergency is True
        assert res1.path == "QUARANTINED_URGENT_HUD"

        # Immediate second emergency within 4-hour token bucket is rate-limited
        res2 = engine.evaluate_salience(features, source_trust=0.05, now=t0 + 1800.0)
        assert res2.is_quarantine_emergency is False
        assert res2.path == "NORMAL"

        # After 4 hours (> 14400s), token bucket refills and permits rescue
        res3 = engine.evaluate_salience(features, source_trust=0.05, now=t0 + 15000.0)
        assert res3.is_quarantine_emergency is True
        assert res3.path == "QUARANTINED_URGENT_HUD"

    def test_path_b_spam_rejection(self):
        engine = BoundedTrustSalienceEngine()

        # Urgent sounding text with spam keywords (crypto, winner, claim now)
        features = {
            "U": 0.95,
            "G": 0.85,
            "p_spam": 0.85,  # High spam probability
            "N": 0.80,
            "E": 0.50,
            "D": 0.0,
            "Stakes": 0.0,
        }
        res = engine.evaluate_salience(features, source_trust=0.05, now=5000.0)
        assert res.is_quarantine_emergency is False
        assert res.path == "NORMAL"


class TestCognitiveV4Phase2SituationalRefractoryBypass:
    """Verifies Refractory-Safe Firing Condition and Direct Escalation Bypass."""

    def test_refractory_bypass_on_direct_escalation(self):
        sit = Situation(
            situation_id="sit_001",
            title="Cluster Latency",
            entities={"cluster_a"},
            tau_accumulator_hours=2.0,
            theta_base=0.70,
            w_acc=0.55,
        )

        t0 = 1000.0
        # Ingest events to fire situation
        sit.accumulate(salience=0.80, timestamp=t0, summary="Warning")
        sit.accumulate(salience=0.85, timestamp=t0 + 10.0, summary="High warning")

        assert sit.is_ready_to_fire(timestamp=t0 + 10.0, threshold=0.70) is True
        sit.fire(timestamp=t0 + 10.0)
        # Put situation into active refractory cooldown for 1800s
        sit.refractory_until = t0 + 1810.0

        # Routine event during refractory period -> BLOCKED
        t_mid = t0 + 500.0
        sit.accumulate(salience=0.40, timestamp=t_mid, summary="Still elevated")
        assert sit.is_ready_to_fire(timestamp=t_mid, threshold=0.70, single_event_salience=0.40) is False

        # Direct High Escalation (salience >= 0.75) -> BYPASSES refractory lock!
        assert sit.is_ready_to_fire(timestamp=t_mid + 5.0, threshold=0.70, single_event_salience=0.82) is True

    def test_noise_floor_and_directedness(self):
        t0 = 1000.0

        # 1. Event below noise floor (salience < 0.15) -> does NOT accumulate
        sit = Situation(situation_id="sit_002", title="Slack Channel Chatter", entities={"chatter"})
        acc0 = sit.accumulate(salience=0.10, timestamp=t0, summary="Noise ping", s_floor=0.15)
        assert acc0 == 0.0
        assert sit.event_count == 0

        # 2. Group channel chatter has directedness 0.40 vs Direct Message 1.0
        acc_dm = sit.accumulate(salience=0.50, timestamp=t0 + 1.0, is_dm_or_mention=True)
        sit_group = Situation(situation_id="sit_003", title="Group Room", entities={"group"})
        acc_group = sit_group.accumulate(salience=0.50, timestamp=t0 + 1.0, is_dm_or_mention=False)

        assert acc_dm > acc_group
        assert acc_group == pytest.approx(acc_dm * 0.40, rel=1e-3)


class TestCognitiveV4Phase2MasterEngineIntegration:
    """End-to-end integration tests for Phase 2 mobile companion and quarantine routing."""

    def test_mobile_bridge_engine_end_to_end(self):
        engine = CognitiveEngineV3(shadow_mode_active=False)
        t0 = 1000.0

        # 1. Heartbeat from mobile companion
        engine.record_sensor_heartbeat("whatsapp_mobile", now=t0)
        assert engine.get_coverage_status("whatsapp_mobile", now=t0) == "ONLINE"

        # 2. Ingest notification via mobile envelope
        env = engine.ingest_mobile_envelope(
            {
                "app_pkg": "com.whatsapp",
                "sender_title": "Priya",
                "text_body": "Did you push the payment gateway release?",
                "thread_key": "wa_priya_pay",
                "action_taken": "POSTED",
                "ts": t0,
            },
            now=t0,
        )
        assert env.sender_title == "Priya"

        # Check situation was created in tracker
        situations = engine.get_active_situations()
        assert any("Priya" in s.title or "whatsapp" in s.title for s in situations)

        # 3. User responds on mobile -> triggers MOBILE_REPLIED action
        resolved_situations = engine.process_user_action(
            action_type="MOBILE_REPLY",
            channel_id="whatsapp_mobile",
            recipient="Priya",
            content="Yes, payment gateway release is live and tested!",
            now=t0 + 30.0,
        )
        assert len(resolved_situations) >= 1

    def test_unknown_sender_quarantine_hud_routing(self):
        engine = CognitiveEngineV3(shadow_mode_active=False)
        t0 = 50000.0

        # Message from an unknown sender with medical emergency prototype words
        decision = engine.process_incoming_event(
            source="whatsapp_mobile",
            kind="chat",
            text="Urgent: Family medical update regarding Dad at City Clinic room 402",
            sender="unknown_stranger_phone",
            source_trust=0.05,  # Unknown sender
            user_idle_seconds=1.0,
            now=t0,
        )

        assert decision is not None
        # Must be routed to QUARANTINED_URGENT_HUD banner, not voice or normal HUD
        assert decision.channel == "QUARANTINED_URGENT_HUD"
        assert decision.is_critical is True
        # Safety gate: Unverified sender must NEVER execute autonomous tools
        assert decision.action_gate_decision.is_autonomous_permitted is False
        assert decision.action_gate_decision.is_tainted is True
        assert "[Unverified Sender" in decision.title
        assert decision.why_card.receptivity_factors["quarantine_path"] == "QUARANTINED_URGENT_HUD"
