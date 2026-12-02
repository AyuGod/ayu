"""
Unit and integration tests for Brain Memory Manager, Vault, memory.db, and Core System.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from brain.memory.manager import (
    DatabaseManager,
    MemoryManager,
    VaultManager,
    get_default_map_path,
    get_memory_manager,
    handle_memory_tool,
    load_memory_map,
)
from core.system import CoreSystem, get_core_system
from speech.live_session_main import LiveSessionEngine, HeadlessSessionUI


class TestMemoryAndCore(unittest.TestCase):
    def setUp(self):
        # Create an isolated temporary test directory
        self.test_dir = tempfile.mkdtemp(prefix="ayu_test_memory_")
        self.test_path = Path(self.test_dir)
        self.db_path = self.test_path / "memory.db"
        self.vault_dir = self.test_path / "vault"
        self.raw_dir = self.vault_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)

        # Populate sample vault files in vault/raw/
        (self.raw_dir / "SOUL.md").write_text(
            "# A.Y.U Core Soul\n## 1. Identity\n- Name: A.Y.U Test\n",
            encoding="utf-8",
        )
        (self.raw_dir / "USER.md").write_text(
            "# User Profile\n## 3. Communication & Style Preferences\n- **Tone**: Calm\n## 7. Profile Changelog\n",
            encoding="utf-8",
        )
        (self.raw_dir / "MEMORIES.md").write_text(
            "# Long-Term Memories\n## 1. Architectural Decisions & Conventions\n## 4. User-Directed Persistent Facts\n",
            encoding="utf-8",
        )

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_database_manager_crud_and_fts(self):
        db = DatabaseManager(self.db_path)
        self.assertTrue(self.db_path.exists())

        # Test session creation
        sess_id = db.start_conversation("sess_1", title="Test Session")
        self.assertEqual(sess_id, "sess_1")

        # Test message logging
        m1 = db.log_message("sess_1", "user", "What is quantum computing?", tokens=5)
        m2 = db.log_message("sess_1", "assistant", "Quantum computing uses qubits.", tokens=6)
        self.assertGreater(m1, 0)
        self.assertGreater(m2, m1)

        # Test get messages
        msgs = db.get_messages("sess_1")
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "user")
        self.assertEqual(msgs[1]["role"], "assistant")

        # Test FTS5 full-text search
        search_hits = db.search_messages("qubits")
        self.assertGreaterEqual(len(search_hits), 1)
        self.assertIn("qubits", search_hits[0]["content"])

        # Test KV store
        db.kv_set("test_cat", "my_key", {"status": "active"})
        val = db.kv_get("test_cat", "my_key")
        self.assertEqual(val, {"status": "active"})

    def test_vault_manager_reading_and_appending(self):
        vault = VaultManager(self.vault_dir)
        status = vault.get_vault_status()
        self.assertTrue(status["exists"])
        self.assertTrue(status["files"]["USER.md"]["exists"])
        self.assertTrue(status["files"]["SOUL.md"]["exists"])
        self.assertTrue(status["files"]["MEMORIES.md"]["exists"])

        # Test read
        self.assertIn("A.Y.U Test", vault.read_soul())
        self.assertIn("Calm", vault.read_user())

        # Test append memory
        ok = vault.append_memory(
            category="arch",
            title="Modular Design",
            content="Separated core from tools.",
            tag="ARCHITECTURE",
        )
        self.assertTrue(ok)
        memories_content = vault.read_memories()
        self.assertIn("[ARCHITECTURE] Modular Design: Separated core from tools.", memories_content)

        # Test update user preference
        pref_ok = vault.update_user_preference(
            category="style",
            key="Response Length",
            value="Terse and direct",
        )
        self.assertTrue(pref_ok)
        user_content = vault.read_user()
        self.assertIn("**Response Length**: Terse and direct", user_content)
        self.assertIn("Updated Response Length: Terse and direct", user_content)

        # Test search vault
        hits = vault.search_vault("Modular Design")
        self.assertGreaterEqual(len(hits), 1)
        self.assertEqual(hits[0]["source"], "MEMORIES (1. Architectural Decisions & Conventions)")

    def test_memory_manager_integration(self):
        mm = MemoryManager(db_path=self.db_path, vault_dir=self.vault_dir)

        # Test save_memory routing (Legacy style)
        res_user = mm.save_memory("preferences", "Language", "Python 3.12")
        self.assertEqual(res_user["status"], "ok")
        self.assertIn("Python 3.12", mm.vault.read_user())

        res_fact = mm.save_memory("architecture", "Database Engine", "SQLite WAL FTS5")
        self.assertEqual(res_fact["status"], "ok")
        self.assertIn("SQLite WAL FTS5", mm.vault.read_memories())

        # Test Approach 1: Self-routing with target="operator"
        res_op = mm.save_memory(
            target="operator",
            section="preferences",
            key="Favorite Fruit",
            value="Dragon Fruit",
        )
        self.assertEqual(res_op["status"], "ok")
        # Verified saved in USER.md
        self.assertIn("**Favorite Fruit**: Dragon Fruit", mm.vault.read_user())
        # Verified dual-synced into MEMORIES.md under Section 4
        memories_content = mm.vault.read_memories()
        self.assertIn("[OPERATOR] Favorite Fruit: Dragon Fruit", memories_content)

        # Test Approach 1: Self-routing with target="memory" (non-operator facts)
        res_sys = mm.save_memory(
            target="memory",
            section="system",
            key="Server Port",
            value="9002",
        )
        self.assertEqual(res_sys["status"], "ok")
        # Stored strictly in MEMORIES.md
        self.assertIn("[SYSTEM] Server Port: 9002", mm.vault.read_memories())
        # NOT stored in USER.md
        self.assertNotIn("Server Port", mm.vault.read_user())

        # Test recall_memory multi-tier search
        recall = mm.recall_memory("Dragon Fruit")
        self.assertGreaterEqual(recall["count"], 1)
        self.assertIn("Dragon Fruit", recall["matches"])

        # Test SimpleMemoryStore drop-in compatibility
        mm.update({"system": {"arch": "x86_64"}})
        search_res = mm.search("x86_64")
        self.assertIn("x86_64", search_res)

        all_kv = mm.get_all()
        self.assertIn("system", all_kv)

        # Test system prompt builder
        context = mm.build_system_context("Base Directive.")
        self.assertIn("Base Directive.", context)
        self.assertIn("[A.Y.U SOUL & OPERATIONAL LAWS]", context)
        self.assertIn("[USER PROFILE & PREFERENCES]", context)

    def test_core_system_connection(self):
        mm = MemoryManager(db_path=self.db_path, vault_dir=self.vault_dir)
        core = CoreSystem(memory=mm, workspace_root=self.test_path)

        # Verify memory binding
        self.assertEqual(core.memory, mm)

        # Log turn via core
        core.log_turn("Hi A.Y.U", "Hello! How can I assist you today?")
        recent = mm.db.get_messages(mm.active_session_id)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0]["content"], "Hi A.Y.U")
        self.assertEqual(recent[1]["content"], "Hello! How can I assist you today?")

        # Check status
        status = core.get_status()
        self.assertEqual(status["system"], "A.Y.U Core")
        self.assertEqual(status["memory"]["status"], "healthy")

    def test_live_session_engine_memory_connection(self):
        ui = HeadlessSessionUI()
        engine = LiveSessionEngine(ui=ui)

        # Verify that engine._memory is connected to MemoryManager
        self.assertIsInstance(engine._memory, MemoryManager)

        # Verify that save_memory and recall_memory work through engine._memory
        save_out = engine._memory.save_memory("notes", "TestNote", "LiveSessionConnected")
        self.assertEqual(save_out["status"], "ok")

        recall_out = engine._memory.recall_memory("TestNote")
        self.assertIn("LiveSessionConnected", recall_out["matches"])

    def test_handle_memory_tool_dispatch(self):
        # Test handle_memory_tool with new self-routing schema
        res = handle_memory_tool("save_memory", {
            "target": "operator",
            "section": "preferences",
            "key": "Favorite Color",
            "value": "Obsidian Black",
        })
        self.assertEqual(res["status"], "ok")

        # Test recall_memory tool execution
        recall = handle_memory_tool("recall_memory", {"query": "Obsidian Black"})
        self.assertIn("Obsidian Black", recall["matches"])

    def test_memory_map_external_file_loading_and_fallback(self):
        # Verify default memory.map file loads cleanly
        default_map = load_memory_map()
        self.assertIn("user_section_map", default_map)
        self.assertIn("system_section_map", default_map)
        self.assertIn("identity", default_map["user_section_map"])
        self.assertIn("architecture", default_map["system_section_map"])

        # Test custom map file in isolated test directory
        custom_map_path = self.test_path / "custom_memory.map"
        custom_map_path.write_text(
            '{"user_section_map": {"custom_pref": "## 3. Communication & Style Preferences"}, "system_section_map": {}}',
            encoding="utf-8",
        )
        loaded_custom = load_memory_map(custom_map_path, reload=True)
        self.assertEqual(
            loaded_custom["user_section_map"].get("custom_pref"),
            "## 3. Communication & Style Preferences",
        )

        # Test graceful fallback when map file is corrupted or empty
        broken_map_path = self.test_path / "broken.map"
        broken_map_path.write_text("INVALID_JSON", encoding="utf-8")
        fallback_data = load_memory_map(broken_map_path, reload=True)
        self.assertIn("user_section_map", fallback_data)

    def test_join_transcript_chunks_accumulation(self):
        from speech.live_session_main import join_transcript_chunks

        chunks = [
            'Your most recent',
            'WhatsApp messages',
            'include a "Thank',
            'you sir" in the DEECE',
            'Debar Even',
            '2025-26',
            'group chat, and a message',
            'in another',
            'chat asking, "Koi',
            'kuch bola tha mujhe?"',
        ]
        merged = join_transcript_chunks(chunks)
        expected = 'Your most recent WhatsApp messages include a "Thank you sir" in the DEECE Debar Even 2025-26 group chat, and a message in another chat asking, "Koi kuch bola tha mujhe?"'
        self.assertEqual(merged, expected)
        self.assertEqual(join_transcript_chunks([]), "")
        self.assertEqual(join_transcript_chunks(["   ", ""]), "")
        self.assertEqual(join_transcript_chunks(["Hello,", "world!"]), "Hello, world!")


if __name__ == "__main__":
    unittest.main()
