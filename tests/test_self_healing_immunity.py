"""
tests/test_self_healing_immunity.py
═══════════════════════════════════════════════════════════════════════════════
Dedicated Test Suite for Self-Healing Immune System & Mistake Prevention.
Verifies the 5-Pillar Protection against "Garbage In, Permanent Garbage Out":
1. Adaptive Trust Tiers & Mathematical Confidence Decay
2. Automatic Negative Feedback Revocation Loop
3. Content Liveness Probing (Husk detection vs Exact Slug)
4. Intent Contrast Bypass ("lower case a y u" vs "A.Y.U")
5. Dynamic Goal Classification (Voice Tool vs Dev Agent)
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
import pytest

from helpers.ai.learning.db import LearningDBManager
from helpers.ai.learning.mistake_vault import MistakeVault
from helpers.ai.learning.reflexion_engine import ReflexionEngine
from brain.cognitive.doubts.grounding_resolver import (
    GroundingDecision,
    GroundingResolver,
    compute_similarity,
    normalize_slug,
)
from helpers.ai.interceptor import dynamic_classify_agent_goal


@pytest.fixture
def isolated_immune_env():
    """Provides a sterile, isolated sandbox for immune system verification."""
    temp_dir = tempfile.mkdtemp()
    db_path = Path(temp_dir) / "immune_test.db"
    db_mgr = LearningDBManager(db_path=db_path)
    vault = MistakeVault(db_mgr)
    reflexion = ReflexionEngine(vault=vault)
    resolver = GroundingResolver(vault=vault)

    yield {
        "temp_dir": Path(temp_dir),
        "db_mgr": db_mgr,
        "vault": vault,
        "reflexion": reflexion,
        "resolver": resolver,
    }
    shutil.rmtree(temp_dir, ignore_errors=True)


class TestSelfHealingImmunity:
    """Verifies all five pillars of the learning immune architecture."""

    # ── Pillar 1: Adaptive Trust Tiers & Confidence Decay ─────────────────────

    def test_trust_tiers_and_decay_formula(self, isolated_immune_env):
        vault: MistakeVault = isolated_immune_env["vault"]

        # 1. Autonomous vaccination enters as PROVISIONAL with confidence capped <= 0.80
        vault.record_alias(
            raw_alias="provisional_folder",
            canonical_value="Z:\\Path\\RealFolder",
            entity_type="DIRECTORY",
            source="AUTONOMOUS_GROUNDING",
            confidence=0.99,  # Should be capped at 0.80
        )

        res = vault.lookup_alias("provisional_folder")
        assert res is not None
        assert res.trust_tier == "PROVISIONAL"
        assert res.confidence <= 0.80
        assert res.penalty_count == 0

        # 2. Apply a penalty: effective confidence decays via:
        # conf * (success + 1) / (success + 3*penalty + 1)
        # 0.80 * (1) / (1 + 3*1) = 0.80 * 1/4 = 0.20
        # Since 0.20 < 0.45, it drops below threshold!
        vault.penalize_alias("provisional_folder", reason="Wrong directory hit")
        res_penalized = vault.lookup_alias("provisional_folder")
        # Should be None because effective confidence decayed below 0.45 threshold
        assert res_penalized is None

        # Verify DB record has penalty tracked
        conn = isolated_immune_env["db_mgr"].get_connection()
        row = conn.execute(
            "SELECT trust_tier, penalty_count FROM entity_aliases WHERE raw_alias='provisional_folder'"
        ).fetchone()
        assert row is not None
        assert row["penalty_count"] == 1

        # 3. User verified aliases have conf=1.0 and USER_VERIFIED tier
        vault.record_alias(
            raw_alias="verified_folder",
            canonical_value="Z:\\Path\\ExactFolder",
            entity_type="DIRECTORY",
            source="USER_CLARIFIED",
            confidence=1.0,
        )
        res_v = vault.lookup_alias("verified_folder")
        assert res_v is not None
        assert res_v.trust_tier == "USER_VERIFIED"
        assert res_v.confidence == 1.0

    # ── Pillar 2: Automatic Negative Feedback Revocation Loop ─────────────────

    def test_negative_feedback_revocation_loop(self, isolated_immune_env):
        vault: MistakeVault = isolated_immune_env["vault"]
        reflexion: ReflexionEngine = isolated_immune_env["reflexion"]

        # Setup a provisional alias that was just applied by the system
        vault.record_alias(
            raw_alias="calc_tool",
            canonical_value="Z:\\Tools\\WrongCalc.exe",
            entity_type="APP",
            source="AUTONOMOUS_GROUNDING",
        )
        # Simulate that dispatcher used this alias
        vault.lookup_alias("calc_tool")
        from helpers.ai.learning import mistake_vault
        assert mistake_vault.LAST_APPLIED_ALIAS == "calc_tool"

        # User gives immediate negative/corrective feedback in the next turn
        user_utterance = "No, that's completely wrong, do not open that"
        feedback_detected = reflexion.detect_corrective_feedback(user_utterance)
        assert feedback_detected is True

        # Process feedback turn
        detected = reflexion.detect_feedback(
            text=user_utterance,
            prior_action_failed=True,
        )
        assert detected.is_corrective is True

        # The bad alias must now be neutralized / revoked
        assert vault.lookup_alias("calc_tool") is None

    # ── Pillar 3: Content Liveness Probing ─────────────────────────────────────

    def test_content_liveness_probing(self, isolated_immune_env):
        temp_dir: Path = isolated_immune_env["temp_dir"]
        resolver: GroundingResolver = isolated_immune_env["resolver"]

        # Create an empty directory husk (0 non-hidden files)
        empty_dir = temp_dir / "EmptyHuskFolder"
        empty_dir.mkdir(parents=True, exist_ok=True)

        # Create a populated directory with actual content
        pop_dir = temp_dir / "PopulatedFolder"
        pop_dir.mkdir(parents=True, exist_ok=True)
        (pop_dir / "main.py").write_text("print('hello')")

        # 1. Fuzzy query matching the empty husk gets demoted to DOUBT
        # Query 'empty_husk' -> matches 'EmptyHuskFolder', but it's an empty husk!
        fuzzy_query = str(temp_dir / "empty_husk")
        res_husk = resolver.resolve(fuzzy_query, entity_type="DIRECTORY")
        assert res_husk.decision == GroundingDecision.DOUBT
        assert "empty husk" in res_husk.explanation.lower()

        # 2. Exact slug match to empty folder still succeeds (e.g. freshly created directory)
        # 'Empty_Husk_Folder' -> exact slug 'emptyhuskfolder'
        exact_slug_query = str(temp_dir / "Empty_Husk_Folder")
        res_exact = resolver.resolve(exact_slug_query, entity_type="DIRECTORY")
        assert res_exact.decision == GroundingDecision.AUTO_CORRECT
        assert Path(res_exact.resolved_target).name == "EmptyHuskFolder"

        # 3. Populated folder succeeds even on fuzzy match
        fuzzy_pop = str(temp_dir / "populated_fold")
        res_pop = resolver.resolve(fuzzy_pop, entity_type="DIRECTORY")
        assert res_pop.decision in (GroundingDecision.AUTO_CORRECT, GroundingDecision.DOUBT)

    # ── Pillar 4: Intent Contrast Bypass ──────────────────────────────────────

    def test_intent_contrast_bypass(self, isolated_immune_env):
        vault: MistakeVault = isolated_immune_env["vault"]

        # Bad alias was accidentally recorded: ayu -> Z:\A.Y.U
        vault.record_alias(
            raw_alias="ayu",
            canonical_value="Z:\\A.Y.U",
            entity_type="DIRECTORY",
            source="AUTONOMOUS_GROUNDING",
            confidence=0.80,
        )

        # Normal query returns the alias
        res1 = vault.lookup_alias("ayu")
        assert res1 is not None

        # When the user explicitly contrasts:
        # "lower case a y u check this folder on Z drive" or "no, small letters ayu"
        user_queries = [
            "lower case a y u check this folder on Z drive",
            "no small letters ayu not dotted",
            "check ayu lowercase only",
            "exact name ayu not A.Y.U",
        ]
        for q in user_queries:
            res_bypassed = vault.lookup_alias("ayu", user_utterance=q)
            # Explicit contrast must bypass the vaccinated alias to prevent false hijacking
            assert res_bypassed is None, f"Failed to bypass for query: {q}"

    # ── Pillar 5: Dynamic Goal Classification (No Hardcoded Regex) ───────────

    def test_dynamic_goal_classification(self):
        # 1. Voice tool requests: single entity searches, locates, checks
        voice_queries = [
            "Check the drive for folder a.bat",
            "Search the Z drive for that file",
            "folder ayu on Z drive",
            "only single AYU file in Z drive",
            "where is config.json located?",
            "find python scripts in Downloads",
            "Check if test.py exists",
        ]
        for q in voice_queries:
            res = dynamic_classify_agent_goal(q)
            assert res["is_overkill"] is True, f"Expected is_overkill=True for '{q}', got {res}"

        # 2. Developer agent requests: complex engineering, builds, git, refactoring
        dev_queries = [
            "Refactor the authentication module and update unit tests across the repository",
            "Implement a new REST API endpoint with database migration and docker compose",
            "Run git status, fix all failing tests, and commit the changes",
            "Build and deploy the frontend production bundle",
            "Debug the memory leak in the background worker pipeline",
        ]
        for q in dev_queries:
            res = dynamic_classify_agent_goal(q)
            assert res["is_overkill"] is False, f"Expected is_overkill=False for '{q}', got {res}"
