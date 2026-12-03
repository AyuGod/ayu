"""
Unit & git-integration tests for scripts/generate_changelog.py.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scripts.generate_changelog import ChangelogError, generate_changelog, main


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout.strip()


class TestGenerateChangelog(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="ayu_changelog_test_"))
        _git(self.repo, "init")
        _git(self.repo, "config", "user.name", "Test User")
        _git(self.repo, "config", "user.email", "test@example.com")

    def tearDown(self):
        if self.repo.exists():
            shutil.rmtree(self.repo, ignore_errors=True)

    def _commit_file(self, filename: str, content: str, message: str) -> str:
        target = self.repo / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        _git(self.repo, "add", filename)
        _git(self.repo, "commit", "-m", message)
        return _git(self.repo, "rev-parse", "HEAD")

    def test_empty_repo_handled_gracefully(self):
        md = generate_changelog(self.repo)
        self.assertIn("# Changelog", md)
        self.assertIn("No surviving commits found", md)

    def test_non_git_directory_raises_changelog_error(self):
        non_git = Path(tempfile.mkdtemp(prefix="ayu_non_git_"))
        try:
            with self.assertRaises(ChangelogError):
                generate_changelog(non_git)
            rc = main(["--repo", str(non_git), "--dry-run"])
            self.assertEqual(rc, 1)
        finally:
            shutil.rmtree(non_git, ignore_errors=True)

    def test_invalid_range_returns_error(self):
        self._commit_file("a.txt", "1\n", "feat: initial file")
        rc = main(["--repo", str(self.repo), "--range", "nonexistent_ref..HEAD", "--dry-run"])
        self.assertEqual(rc, 1)

    def test_categorization_and_changelog_only_skip(self):
        self._commit_file("a.py", "x = 1\n", "feat(core): add feature A")
        self._commit_file("b.py", "y = 2\n", "fix: resolve crash in worker")
        self._commit_file("README.md", "# Docs\n", "docs: update readme")
        self._commit_file("CHANGELOG.md", "# Old\n", "docs: manual changelog update")

        md = generate_changelog(self.repo)
        self.assertIn("### Added", md)
        self.assertIn("**core:** add feature A", md)
        self.assertIn("### Fixed", md)
        self.assertIn("resolve crash in worker", md)
        self.assertIn("### Docs", md)
        self.assertIn("update readme", md)
        self.assertNotIn("manual changelog update", md)

    def test_explicit_git_revert_cancels_both_commits(self):
        self._commit_file("base.txt", "base\n", "feat: base setup")
        bad_sha = self._commit_file("bad.txt", "oops\n", "feat: experimental broken feature")
        _git(self.repo, "revert", "--no-edit", bad_sha)

        md = generate_changelog(self.repo)
        self.assertIn("base setup", md)
        self.assertNotIn("experimental broken feature", md)
        self.assertNotIn('Revert "', md)

    def test_double_revert_keeps_original_commit(self):
        self._commit_file("base.txt", "base\n", "feat: base setup")
        feat_sha = self._commit_file("feat.txt", "good\n", "feat: useful feature")
        _git(self.repo, "revert", "--no-edit", feat_sha)
        rev1_sha = _git(self.repo, "rev-parse", "HEAD")
        _git(self.repo, "revert", "--no-edit", rev1_sha)

        md = generate_changelog(self.repo)
        self.assertIn("useful feature", md)
        self.assertNotIn('Revert "', md)

    def test_manual_net_zero_undo_is_cancelled(self):
        self._commit_file("app.py", "v = 1\n", "feat: initial app")
        self._commit_file("app.py", "v = 2\n", "feat: temporary tweak")
        self._commit_file("app.py", "v = 1\n", "chore: undo temporary tweak manually")

        md = generate_changelog(self.repo)
        self.assertIn("initial app", md)
        self.assertNotIn("temporary tweak", md)
        self.assertNotIn("undo temporary tweak manually", md)

    def test_cli_write_and_check_mode(self):
        self._commit_file("app.py", "v = 1\n", "feat: initial app")
        rc_write = main(["--repo", str(self.repo)])
        self.assertEqual(rc_write, 0)
        self.assertTrue((self.repo / "CHANGELOG.md").is_file())

        rc_check_ok = main(["--repo", str(self.repo), "--check"])
        self.assertEqual(rc_check_ok, 0)

        self._commit_file("app.py", "v = 2\n", "fix: patch bug")
        rc_check_stale = main(["--repo", str(self.repo), "--check"])
        self.assertEqual(rc_check_stale, 1)


if __name__ == "__main__":
    unittest.main()
