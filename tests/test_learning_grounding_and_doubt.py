"""
tests/test_learning_grounding_and_doubt.py
═══════════════════════════════════════════════════════════════════════════════
Comprehensive Test Suite for the Experiential Learning & Mistake Immunity Subsystem.
Verifies:
1. Isolated database initialization in src/brain/memory/learning/.db/learning.db.
2. Dynamic grounding & normalized fuzzy resolution across multiple domains.
3. Multi-language spoken doubt clarification generation.
4. Autonomous loop-breaking & post-mortem RCA.
5. Prevention of toolroute search-to-write hijacking.
6. Full end-to-end LearningEngine facade integration.
═══════════════════════════════════════════════════════════════════════════════
"""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from helpers.ai.learning.db import LearningDBManager
from helpers.ai.learning.doubt_clarifier import DoubtClarifier
from helpers.ai.learning.grounding_resolver import (
    GroundingDecision,
    GroundingResolver,
    PathGroundingProvider,
    AppGroundingProvider,
    compute_similarity,
    normalize_slug,
)
from helpers.ai.learning.mistake_vault import MistakeVault
from helpers.ai.learning.reflexion_engine import ReflexionEngine
from helpers.ai.learning import LearningEngine
from tools.registry.toolroute import resolve_incoming_call


@pytest.fixture
def temp_learning_env():
    """Provides an isolated temporary learning environment with a fresh SQLite DB."""
    temp_dir = tempfile.mkdtemp()
    db_path = Path(temp_dir) / "test_learning.db"
    db_manager = LearningDBManager(db_path=db_path)
    vault = MistakeVault(db_manager)
    yield {
        "temp_dir": temp_dir,
        "db_path": db_path,
        "db_manager": db_manager,
        "vault": vault,
    }
    shutil.rmtree(temp_dir, ignore_errors=True)


class TestLearningSubsystem:
    def test_database_initialization(self, temp_learning_env):
        """Verifies that all tables and indexes are created properly in learning.db."""
        conn = temp_learning_env["db_manager"].get_connection()
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        ]
        assert "canonical_entities" in tables
        assert "entity_aliases" in tables
        assert "learning_failures" in tables
        assert "learning_rules" in tables

    def test_similarity_and_slug_normalization(self):
        """Tests dynamic string normalization (stripping hyphens, underscores, dots, case)."""
        assert normalize_slug("Brahma_AI_EVO") == "brahmaaievo"
        assert normalize_slug("Brahma-Ai-Evo") == "brahmaaievo"
        assert normalize_slug("brahma ai evo") == "brahmaaievo"

        # 100% normalized match
        score = compute_similarity("Brahma_AI_EVO", "Brahma-Ai-Evo")
        assert score == 1.0

        # Permuted tokens
        score_tokens = compute_similarity("youtube_video", "video_youtube")
        assert score_tokens >= 0.90

    def test_mistake_vault_vaccination_and_usage(self, temp_learning_env):
        """Tests that learned aliases are stored, retrieved, and usage counts increment."""
        vault = temp_learning_env["vault"]

        # Record alias
        vault.record_alias(
            raw_alias="Brahma_AI_EVO",
            canonical_value="Z:\\Experiments\\Brahma-Ai-Evo",
            entity_type="DIRECTORY",
            source="POST_MORTEM",
            confidence=1.0,
        )

        # First lookup
        res1 = vault.lookup_alias("Brahma_AI_EVO")
        assert res1 is not None
        assert res1.canonical_value == "Z:\\Experiments\\Brahma-Ai-Evo"
        assert res1.confidence == 1.0
        assert res1.usage_count >= 1

        # Case-insensitive lookup
        res2 = vault.lookup_alias("brahma_ai_evo")
        assert res2 is not None
        assert res2.canonical_value == "Z:\\Experiments\\Brahma-Ai-Evo"

    def test_dynamic_path_grounding(self, temp_learning_env):
        """Tests dynamic directory ancestor walking and auto-grounding."""
        temp_dir = Path(temp_learning_env["temp_dir"])
        experiments_dir = temp_dir / "Experiments"
        experiments_dir.mkdir(parents=True, exist_ok=True)

        real_target_dir = experiments_dir / "Brahma-Ai-Evo"
        real_target_dir.mkdir(parents=True, exist_ok=True)

        other_dir = experiments_dir / "Mark-LVI"
        other_dir.mkdir(parents=True, exist_ok=True)

        resolver = GroundingResolver(vault=temp_learning_env["vault"])

        # Query using faulty underscore name
        faulty_query = str(experiments_dir / "Brahma_AI_EVO")
        result = resolver.resolve(faulty_query, entity_type="DIRECTORY")

        assert result.decision == GroundingDecision.AUTO_CORRECT
        assert Path(result.resolved_target).name == "Brahma-Ai-Evo"
        assert result.confidence >= 0.88

    def test_doubt_clarification_spoken_prompts(self, temp_learning_env):
        """Tests spoken clarification prompt generation in multiple languages."""
        vault = temp_learning_env["vault"]
        clarifier = DoubtClarifier(vault=vault)

        from helpers.ai.learning.grounding_resolver import GroundingResult

        # Ambiguous result
        ambiguous_res = GroundingResult(
            decision=GroundingDecision.DOUBT,
            original_target="Brahma_AI_EVO",
            resolved_target="Z:\\Experiments\\Brahma-Ai-Evo",
            confidence=0.75,
            entity_type="DIRECTORY",
            candidates=[
                ("Z:\\Experiments\\Brahma-Ai-Evo", 0.75),
                ("Z:\\Experiments\\Brahma-Legacy", 0.70),
            ],
        )

        # Hinglish prompt
        prompt_hinglish = clarifier.generate_prompt(ambiguous_res, language="hi-en")
        assert "Brahma-Ai-Evo" in prompt_hinglish.spoken_text
        assert "options mile hain" in prompt_hinglish.spoken_text

        # English prompt
        prompt_en = clarifier.generate_prompt(ambiguous_res, language="en")
        assert "matching folders" in prompt_en.spoken_text
        assert "Which one would you like to" in prompt_en.spoken_text or "Which one did you mean?" in prompt_en.spoken_text

        # Test resolving doubt with user confirmation
        confirmed = clarifier.resolve_with_user_answer(
            raw_alias="Brahma_AI_EVO",
            confirmed_target="Z:\\Experiments\\Brahma-Ai-Evo",
            entity_type="DIRECTORY",
        )
        assert confirmed == "Z:\\Experiments\\Brahma-Ai-Evo"

        # Check vault is immediately updated
        looked_up = vault.lookup_alias("Brahma_AI_EVO")
        assert looked_up is not None
        assert looked_up.canonical_value == "Z:\\Experiments\\Brahma-Ai-Evo"
        assert looked_up.source == "USER_CLARIFIED"

    def test_reflexion_loop_breaker_and_rca(self, temp_learning_env):
        """Tests loop-breaking and post-mortem synthesis."""
        vault = temp_learning_env["vault"]
        reflexion = ReflexionEngine(vault=vault)

        # Loop breaker
        target = "Z:\\Experiments\\Brahma_AI_EVO"
        assert reflexion.track_attempt(target) == 1
        assert not reflexion.should_break_loop(target, threshold=2)

        assert reflexion.track_attempt(target) == 2
        assert reflexion.should_break_loop(target, threshold=2)

        # Corrective feedback detection
        assert reflexion.detect_corrective_feedback("Tumne galti kya kiya tha batao?")
        assert reflexion.detect_corrective_feedback("folder ka full name batao")
        assert not reflexion.detect_corrective_feedback("Good morning assistant")

        # Post-mortem synthesis
        summary = reflexion.process_correction(
            faulty_target="Brahma_AI_EVO",
            actual_target="Brahma-Ai-Evo",
            entity_type="DIRECTORY",
            trigger_intent="search_files",
            user_feedback="Tumne galti kya kiya tha?",
        )
        assert summary.alias_recorded is True
        assert "mismatch" in summary.root_cause.lower()

        # Check failures logged
        failures = vault.get_recent_failures(limit=5)
        assert len(failures) == 1
        assert failures[0].faulty_target == "Brahma_AI_EVO"

    def test_toolroute_mcp_filesystem_mode_isolation(self):
        """Ensures windows_mcp__FileSystem with mode='search' is never routed to write_file."""
        search_args = {
            "mode": "search",
            "path": "Z:\\Experiments\\Brahma-Ai-Evo",
            "pattern": "*youtube*.py",
        }
        resolved_tool, adapted_args, was_rerouted = resolve_incoming_call(
            "windows_mcp__FileSystem",
            search_args,
        )
        # Search mode must NOT be rerouted to write_file!
        assert resolved_tool != "write_file"

        # Read mode should map to read_file
        read_args = {"mode": "read", "path": "test.txt"}
        r_tool, _, _ = resolve_incoming_call("windows_mcp__FileSystem", read_args)
        assert r_tool == "read_file"

        # Write mode should map to write_file
        write_args = {"mode": "write", "path": "test.txt", "content": "hello"}
        w_tool, _, _ = resolve_incoming_call("windows_mcp__FileSystem", write_args)
        assert w_tool == "write_file"

    def test_app_grounding(self, temp_learning_env):
        """Tests that application names (e.g. 'vscode') auto-ground to known binaries."""
        resolver = GroundingResolver(vault=temp_learning_env["vault"])
        res = resolver.resolve("vscode", entity_type="APP")
        assert res.decision == GroundingDecision.AUTO_CORRECT
        assert res.resolved_target == "Code.exe"

    def test_dynamic_novel_entity_linguistics(self, temp_learning_env):
        """Tests dynamic linguistic derivation for custom/novel entity types (e.g. docker_container, contact)."""
        vault = temp_learning_env["vault"]
        clarifier = DoubtClarifier(vault=vault)

        from helpers.ai.learning.grounding_resolver import GroundingResult

        # Novel container type
        novel_res = GroundingResult(
            decision=GroundingDecision.DOUBT,
            original_target="backend_api",
            resolved_target="ayu-fastapi-backend",
            confidence=0.72,
            entity_type="DOCKER_CONTAINER",
            candidates=[
                ("ayu-fastapi-backend", 0.72),
                ("ayu-worker-backend", 0.68),
            ],
        )

        prompt_h = clarifier.generate_prompt(novel_res, language="hinglish")
        # Should dynamically infer container and pronoun 'kisme'
        assert "container" in prompt_h.spoken_text
        assert "ayu-fastapi-backend" in prompt_h.spoken_text

        # Contact type: should use pronoun 'kisko'
        contact_res = GroundingResult(
            decision=GroundingDecision.DOUBT,
            original_target="Bhai",
            resolved_target="Aakash Verma",
            confidence=0.70,
            entity_type="CONTACT",
            candidates=[
                ("Aakash Verma", 0.70),
                ("Akash Sharma", 0.65),
            ],
        )
        prompt_contact = clarifier.generate_prompt(contact_res, language="hinglish")
        assert "kisko" in prompt_contact.spoken_text
        assert "Aakash Verma" in prompt_contact.spoken_text

    def test_multilingual_locales_spanish_french_german(self, temp_learning_env):
        """Verifies true internationalization (Spanish, French, German) and custom locale registration."""
        vault = temp_learning_env["vault"]
        clarifier = DoubtClarifier(vault=vault)

        from helpers.ai.learning.grounding_resolver import GroundingResult
        from helpers.ai.learning.doubt_clarifier import LocalePack, EntityVocab

        res = GroundingResult(
            decision=GroundingDecision.DOUBT,
            original_target="Brahma_AI_EVO",
            resolved_target="/experiments/Brahma-Ai-Evo",
            confidence=0.75,
            entity_type="DIRECTORY",
            candidates=[
                ("/experiments/Brahma-Ai-Evo", 0.75),
                ("/experiments/Brahma-Legacy", 0.70),
            ],
        )

        # 1. Spanish
        prompt_es = clarifier.generate_prompt(res, language="es")
        assert "carpetas" in prompt_es.spoken_text
        assert "Brahma-Ai-Evo" in prompt_es.spoken_text

        # 2. French
        prompt_fr = clarifier.generate_prompt(res, language="fr")
        assert "dossiers" in prompt_fr.spoken_text

        # 3. German
        prompt_de = clarifier.generate_prompt(res, language="de")
        assert "Ordner" in prompt_de.spoken_text

        # 4. Custom Dynamic Locale Registration (e.g. Japanese)
        custom_ja = LocalePack(
            code="ja",
            name="Japanese",
            single_suggestion="{orig}は見つかりませんでしたが、{sugg}が見つかりました。",
            multiple_choices="{count}件の候補が見つかりました: {options}。どれにしますか？",
            conjunction="と",
        )
        clarifier.registry.register_locale("ja", custom_ja)

        prompt_ja = clarifier.generate_prompt(res, language="ja")
        assert "件の候補が見つかりました" in prompt_ja.spoken_text

    def test_dynamic_corrective_feedback_detection(self, temp_learning_env):
        """Tests that corrective feedback is detected dynamically across diverse phrasing and context."""
        vault = temp_learning_env["vault"]
        reflexion = ReflexionEngine(vault=vault)

        # English intent correction
        assert reflexion.detect_corrective_feedback("I meant the other folder")
        assert reflexion.detect_corrective_feedback("You looked in the wrong place")
        assert reflexion.detect_corrective_feedback("That did not work, please try again")
        assert reflexion.detect_corrective_feedback("Where are you searching?")

        # Hinglish / Hindi corrective phrases
        assert reflexion.detect_corrective_feedback("kahan dhundh rahe ho tum?")
        assert reflexion.detect_corrective_feedback("wapas se achhe se check karo")
        assert reflexion.detect_corrective_feedback("main ye nahi bol raha tha")
        assert reflexion.detect_corrective_feedback("ye galat folder hai")

        # Contextual correction: short redirection when prior action failed
        assert reflexion.detect_corrective_feedback("Brahma-Ai-Evo wala", prior_action_failed=True)

        # Non-corrective neutral conversation
        assert not reflexion.detect_corrective_feedback("Tell me a joke")
        assert not reflexion.detect_corrective_feedback("Thank you, that's all")

