# tests/test_mgc_providers.py
"""Tests for MGC multi-provider AI resolution and detection."""

import os
import pytest
from mgc.providers import (
    AIResolution,
    BaseAIProvider,
    detect_provider,
    get_provider,
    resolve_ai_mode,
)
from mgc.providers.base import BaseAIProvider
from mgc.ui import badge, bold, colorize, cyan, green, print_table, red, yellow


def test_detect_provider_by_key_signature():
    assert detect_provider(api_key="sk-ant-test12345")[0] == "anthropic"
    assert detect_provider(api_key="sk-or-test12345")[0] == "openrouter"
    assert detect_provider(api_key="AIzaSyTest12345")[0] == "gemini"
    assert detect_provider(api_key="sk-openai12345")[0] == "openai"


def test_detect_provider_explicit():
    prov, key = detect_provider(explicit_provider="gemini", api_key="custom-key")
    assert prov == "gemini"
    assert key == "custom-key"


def test_extract_json_markdown_blocks():
    raw_markdown = """
    Here is your classification verdict:
    ```json
    {
        "receives_messages": true,
        "platform": "telegram",
        "mechanism": "polling",
        "direction": "inbound",
        "confidence": 0.95,
        "reason": "Uses Telethon updates listener"
    }
    ```
    Hope this helps!
    """
    parsed = BaseAIProvider.extract_json(raw_markdown)
    assert parsed["receives_messages"] is True
    assert parsed["platform"] == "telegram"
    assert parsed["mechanism"] == "polling"
    assert parsed["direction"] == "inbound"
    assert parsed["confidence"] == 0.95


def test_extract_json_malformed_fallback():
    with pytest.raises(Exception):
        BaseAIProvider.extract_json("not valid json at all")


def test_resolve_ai_mode_forced_offline():
    res = resolve_ai_mode(requested_mode="offline")
    assert res.effective_mode == "offline"
    assert res.provider is None


def test_resolve_ai_mode_auto_without_keys(monkeypatch):
    monkeypatch.delenv("MGC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    res = resolve_ai_mode(requested_mode="auto")
    assert res.effective_mode == "offline"
    assert "No MGC_API_KEY or provider key configured" in res.reason


def test_resolve_ai_mode_auto_with_gemini_key(monkeypatch):
    monkeypatch.setenv("MGC_API_KEY", "AIzaSyMockKeyForUnitTesting")
    res = resolve_ai_mode(requested_mode="auto")
    if res.has_internet:
        assert res.effective_mode == "online"
        assert res.provider_name == "gemini"
        assert res.provider is not None
        assert res.provider.model == "gemini-3.5-flash-lite"


def test_ui_styling_helpers():
    assert "ACTIVE" in badge("ACTIVE", "green")
    assert "bold" in bold("bold")
    assert "color" in cyan("color")

