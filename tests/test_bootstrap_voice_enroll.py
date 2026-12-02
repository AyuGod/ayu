"""
tests/test_bootstrap_voice_enroll.py
Unit tests for automatic `enroll_gui.py` launch after bootloader preflight.
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def _load_bootstrap_module():
    launcher_dir = Path(__file__).resolve().parents[1] / "src" / "dashboard.ts" / ".launcher"
    spec = importlib.util.spec_from_file_location("test_dts_bootstrap", str(launcher_dir / "bootstrap.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_dts_bootstrap"] = mod
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestBootstrapVoiceEnroll(unittest.TestCase):
    def test_launches_enroll_gui_only_when_no_voiceprint_exists(self):
        boot = _load_bootstrap_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vp_dir = root / "src" / "speech" / "filters" / ".voiceprints"
            vp_dir.mkdir(parents=True, exist_ok=True)

            self.assertFalse(boot.has_enrolled_voiceprint(root))

            with patch.object(boot.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as mock_run:
                res = boot.ensure_voice_enrolled(project_root=root, quiet=True)
            mock_run.assert_called_once()
            cmd = mock_run.call_args[0][0]
            self.assertEqual(cmd[1:], ["-m", "src.speech.filters.enroll_gui"])
            self.assertTrue(res["launched"])

            # Create a dummy .npz voiceprint -> should NOT launch enroll_gui
            (vp_dir / "Boss.npz").write_bytes(b"npz")
            self.assertTrue(boot.has_enrolled_voiceprint(root))

            with patch.object(boot.subprocess, "run") as mock_run2:
                res2 = boot.ensure_voice_enrolled(project_root=root, quiet=True)
            mock_run2.assert_not_called()
            self.assertTrue(res2["enrolled"])
            self.assertFalse(res2["launched"])

    def test_run_onboarding_preflight_calls_voice_enroll_after_models_ready(self):
        boot = _load_bootstrap_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.object(boot, "ensure_env_initialized", return_value={"created": False, "has_frontend_key": True, "has_llm_key": True, "env_path": str(root / ".env")}),
                patch.object(boot, "ensure_all_models", return_value={"present": ["silero_vad.onnx"], "downloaded": [], "missing": [], "errors": {}, "all_ready": True}),
                patch.object(boot.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as mock_run,
            ):
                res = boot.run_onboarding_preflight(project_root=root, quiet=True)
            mock_run.assert_called_once()
            self.assertTrue(res["voice"]["launched"])


if __name__ == "__main__":
    unittest.main()
