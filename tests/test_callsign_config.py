"""Tests for global USER_CALLSIGN / BOT_CALLSIGN configuration and onboarding setup."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _load_bootstrap():
    launcher_dir = SRC / ".launcher"
    spec = importlib.util.spec_from_file_location("test_callsign_bootstrap", str(launcher_dir / "bootstrap.py"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_callsign_bootstrap"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_default_and_custom_callsigns(tmp_path: Path, monkeypatch) -> None:
    import core.config as cfg
    from actions.user import get_bot_name, get_user_name
    from brain.awareness.proactive.hooks.user_and_focus_hooks import safe_get_user_name

    monkeypatch.delenv("AYU_USER_CALLSIGN", raising=False)
    monkeypatch.delenv("AYU_BOT_CALLSIGN", raising=False)

    assert cfg.DEFAULT_USER_CALLSIGN == "Boss"
    assert cfg.DEFAULT_BOT_CALLSIGN == "AYU"

    env_file = tmp_path / ".env"
    settings_file = tmp_path / "app_settings.json"
    env_file.write_text("GEMINI_API_KEY_MAIN=test\n", encoding="utf-8")

    try:
        u, b = cfg.set_callsigns(
            user_callsign="Commander",
            bot_callsign="Jarvis",
            env_path=env_file,
            settings_path=settings_file,
        )
        assert (u, b) == ("Commander", "Jarvis")
        monkeypatch.setenv("AYU_USER_CALLSIGN", u)
        monkeypatch.setenv("AYU_BOT_CALLSIGN", b)
        assert cfg.get_user_callsign() == "Commander"
        assert cfg.get_bot_callsign() == "Jarvis"
        assert get_user_name() == "Commander"
        assert get_bot_name() == "Jarvis"
        assert safe_get_user_name() == "Commander"

        env_text = env_file.read_text(encoding="utf-8")
        assert "AYU_USER_CALLSIGN=Commander" in env_text
        assert "AYU_BOT_CALLSIGN=Jarvis" in env_text
        saved = json.loads(settings_file.read_text(encoding="utf-8"))
        assert saved["user_callsign"] == "Commander"
        assert saved["bot_callsign"] == "Jarvis"
    finally:
        monkeypatch.delenv("AYU_USER_CALLSIGN", raising=False)
        monkeypatch.delenv("AYU_BOT_CALLSIGN", raising=False)
        cfg.USER_CALLSIGN = cfg.get_user_callsign()
        cfg.BOT_CALLSIGN = cfg.get_bot_callsign()


def test_bootstrap_ensure_callsigns_interactive_and_non_interactive(tmp_path: Path, monkeypatch) -> None:
    import core.config as cfg

    boot = _load_bootstrap()
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY_MAIN=abc\n", encoding="utf-8")

    monkeypatch.delenv("AYU_USER_CALLSIGN", raising=False)
    monkeypatch.delenv("AYU_BOT_CALLSIGN", raising=False)

    try:
        # Interactive TTY prompt sets custom names
        with (
            patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: True)),
            patch("builtins.input", side_effect=["Captain", "Nova"]),
        ):
            res = boot.ensure_callsigns_configured(project_root=tmp_path, quiet=True)
        assert res["prompted"] is True
        assert res["updated"] is True
        assert res["user_callsign"] == "Captain"
        assert res["bot_callsign"] == "Nova"

        # Second run sees existing config -> does NOT re-prompt
        with (
            patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: True)),
            patch("builtins.input", side_effect=AssertionError("should not prompt again")),
        ):
            res2 = boot.ensure_callsigns_configured(project_root=tmp_path, quiet=True)
        assert res2["prompted"] is False
        assert res2["user_callsign"] == "Captain"
        assert res2["bot_callsign"] == "Nova"
    finally:
        monkeypatch.delenv("AYU_USER_CALLSIGN", raising=False)
        monkeypatch.delenv("AYU_BOT_CALLSIGN", raising=False)
        cfg.USER_CALLSIGN = cfg.get_user_callsign()
        cfg.BOT_CALLSIGN = cfg.get_bot_callsign()


def test_startup_and_phrasing_use_dynamic_callsigns(monkeypatch) -> None:
    import datetime

    from brain.awareness.proactive.contracts import (
        ModalityTier,
        ProactiveEvent,
        ProactivePOV,
        SocialDecision,
        UserFlowState,
    )
    from brain.awareness.proactive.delivery.companion_phrasing import CompanionPhrasing
    from brain.awareness.proactive.situation import SituationEngine
    from brain.awareness.proactive.startup import StartupContext, StartupGreeter

    monkeypatch.setenv("AYU_USER_CALLSIGN", "Chief")
    monkeypatch.setenv("AYU_BOT_CALLSIGN", "Vega")

    ctx = StartupContext(
        now_dt=datetime.datetime(2026, 12, 5, 10, 0),
        user_name="Chief",
        time_bucket="morning",
        salutation="Good morning Chief",
        is_first_boot_today=True,
        boot_count_today=1,
        seconds_since_last_boot=None,
        activity_summary="coding",
        in_call_or_sensitive=False,
    )
    prompt = StartupGreeter().render_prompt(ctx)
    assert "Chief" in prompt
    assert "Vega" in prompt
    assert "Boss" not in prompt

    ev = ProactiveEvent(
        pov=ProactivePOV.SYSTEM,
        event_type="CUSTOM",
        title="Build Ready",
        message="All checks green.",
        severity=0.7,
        urgency=0.7,
    )
    dec = SocialDecision(action="DELIVER", tier=ModalityTier.SOFT_VOICE_NUDGE, events=[ev], reason="ok")
    sit = SituationEngine().evaluate(now=1700000000.0)
    sit.flow_state = UserFlowState.TASK_BREAKPOINT
    turn = CompanionPhrasing.render(dec, sit)
    assert "Chief" in turn.spoken_prompt
    assert "Boss" not in turn.spoken_prompt
