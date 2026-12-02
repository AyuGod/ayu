"""
Tests for Surgical 9-Strategy Fuzzy Editing, V4A Atomic Patching,
Cross-Agent File State Guards, and Shadow-Git Checkpoints / Undo.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from helpers.agent.tools.checkpoints import WorkspaceCheckpointStore
from helpers.agent.tools.editing import (
    WorkspaceFileGuard,
    apply_patch_bundle,
    surgical_replace,
)
from tools.registry.dispatcher import dispatch_tool


class TestSurgicalEditAndPatch(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="ayu_patch_test_"))

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_fuzzy_strategies_and_escape_drift(self):
        content = "def greet(name):\r\n    msg = \u201cHello\u201d\r\n    return f\"{msg} {name}\"\r\n"
        # Indentation + Unicode smart quote match, preserving CRLF
        updated, count, strat, err = surgical_replace(
            content,
            'def greet(name):\n  msg = "Hello"\n  return f"{msg} {name}"',
            'def greet(name):\n  msg = "Hi"\n  return f"{msg} {name}"',
        )
        self.assertIsNone(err)
        self.assertEqual(count, 1)
        self.assertIn("\r\n", updated)
        self.assertIn('"Hi"', updated)

        # Escape drift detection blocks accidental \' leakage when context_aware matches
        _, cnt_d, _, err_d = surgical_replace(
            "def f():\n    x = 'hello user welcome back'\n",
            "  x = \\'hello user welcome back\\'",
            "  x = \\'goodbye user welcome back\\'",
        )
        self.assertEqual(cnt_d, 0)
        self.assertIn("Escape-drift", err_d)

    def test_v4a_atomic_patch_validation_and_apply(self):
        f1 = self.temp_dir / "mod.py"
        f1.write_text("alpha = 1\nbeta = 2\n", encoding="utf-8")

        # Invalid 2nd hunk must roll back validation with zero disk mutation
        bad_patch = (
            "*** Begin Patch\n"
            "*** Add File: created.txt\n"
            "+should not exist\n"
            "*** Update File: mod.py\n"
            "@@ alpha @@\n"
            "-alpha = 1\n"
            "+alpha = 99\n"
            "@@ missing @@\n"
            "-nonexistent_line = 0\n"
            "+nonexistent_line = 1\n"
            "*** End Patch\n"
        )
        res_bad = apply_patch_bundle(bad_patch, workspace_root=self.temp_dir)
        self.assertFalse(res_bad["success"])
        self.assertFalse((self.temp_dir / "created.txt").exists())
        self.assertIn("alpha = 1", f1.read_text(encoding="utf-8"))

        # Valid patch applies UPDATE + ADD + MOVE cleanly
        good_patch = (
            "*** Begin Patch\n"
            "*** Update File: mod.py\n"
            "-alpha = 1\n"
            "+alpha = 10\n"
            "*** Add File: helper.py\n"
            "+def ok(): return True\n"
            "*** End Patch\n"
        )
        res_ok = apply_patch_bundle(good_patch, workspace_root=self.temp_dir)
        self.assertTrue(res_ok["success"], res_ok)
        self.assertIn("alpha = 10", f1.read_text(encoding="utf-8"))
        self.assertTrue((self.temp_dir / "helper.py").is_file())


class TestFileGuardAndCheckpoints(unittest.TestCase):
    def setUp(self):
        self.proj_dir = Path(tempfile.mkdtemp(prefix="ayu_cp_proj_"))
        self.store_base = Path(tempfile.mkdtemp(prefix="ayu_cp_store_"))

    def tearDown(self):
        shutil.rmtree(self.proj_dir, ignore_errors=True)
        shutil.rmtree(self.store_base, ignore_errors=True)

    def test_cross_agent_stale_write_detection(self):
        target = self.proj_dir / "shared.py"
        target.write_text("v1\n", encoding="utf-8")

        guard = WorkspaceFileGuard()
        guard.record_file_read("agent_a", str(target), is_partial=False)
        guard.record_file_write("agent_b", str(target))

        warn = guard.detect_stale_write("agent_a", str(target))
        self.assertIsNotNone(warn)
        self.assertIn("agent_b", warn)

    def test_shadow_git_checkpoint_preserves_user_edits_on_restore(self):
        agent_file = self.proj_dir / "agent_owned.py"
        human_file = self.proj_dir / "human_owned.py"
        agent_file.write_text("initial = 1\n", encoding="utf-8")
        human_file.write_text("human = 1\n", encoding="utf-8")

        store = WorkspaceCheckpointStore(base_dir=self.store_base, skip_temp_dirs=False)
        snap = store.ensure_checkpoint(str(self.proj_dir), reason="baseline", allow_temp=True)
        self.assertIsNotNone(snap)

        # Agent modifies agent_file and records in ledger
        agent_file.write_text("initial = 2\n", encoding="utf-8")
        store.record_agent_write(str(agent_file), working_dir=str(self.proj_dir))

        # Agent also touches human_file initially, then user manually edits human_file afterwards
        human_file.write_text("human = 2\n", encoding="utf-8")
        store.record_agent_write(str(human_file), working_dir=str(self.proj_dir))
        human_file.write_text("human = 999  # manual edit!\n", encoding="utf-8")

        # User repo has NO .git created inside proj_dir
        self.assertFalse((self.proj_dir / ".git").exists())

        restored = store.restore_checkpoint(str(self.proj_dir), commit_hash=snap, safe=True, allow_temp=True)
        self.assertTrue(restored["success"], restored)
        self.assertEqual(agent_file.read_text(encoding="utf-8"), "initial = 1\n")
        # Human edit MUST survive safe rollback!
        self.assertIn("manual edit!", human_file.read_text(encoding="utf-8"))
        self.assertTrue(len(restored["skipped_user_edits"]) >= 1)


class TestDispatcherUndoIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_undo_list_returns_ok_gracefully(self):
        tmp = Path(tempfile.mkdtemp(prefix="ayu_undo_"))
        try:
            res = await dispatch_tool("undo", {"action": "list"}, context={"workspace_root": tmp})
            self.assertTrue(res["success"])
            self.assertEqual(res["status"], "ok")
        finally:
            import shutil as _shutil
            _shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

