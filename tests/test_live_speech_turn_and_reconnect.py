"""
tests/test_live_speech_turn_and_reconnect.py
═══════════════════════════════════════════════════════════════════════════════
Verification suite for:
1. _is_network_offline_error detection (socket.gaierror, WSA network errnos, ExceptionGroup)
2. Consecutive set_state deduplication in LiveSessionEngine._ui
3. connect_live_websocket fail-fast on DNS/network outage (no 6-model ladder spam)
4. run_live_session clean RECONNECTING state & fresh-only Connected log
5. SileroVADFilter expanded pre-roll (4) and hangover (6)
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import errno
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import MagicMock, patch

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC = _PROJECT_ROOT / "src"
for p in (_SRC, _PROJECT_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from speech.frontend_engine import (
    HeadlessSessionUI,
    LiveSessionEngine,
    _is_network_offline_error,
)
from speech import vad as speech_vad


class TestNetworkOfflineDetection(unittest.TestCase):
    def test_detects_gaierror_and_offline_oserror(self):
        self.assertTrue(_is_network_offline_error(socket.gaierror(11001, "getaddrinfo failed")))
        self.assertTrue(_is_network_offline_error(OSError(errno.ENETUNREACH, "Network unreachable")))
        self.assertTrue(_is_network_offline_error(OSError(10065, "No route to host")))
        grp = ExceptionGroup("wrapped", [socket.gaierror(11001, "getaddrinfo failed")])
        self.assertTrue(_is_network_offline_error(grp))

    def test_rejects_non_network_errors(self):
        self.assertFalse(_is_network_offline_error(RuntimeError("boom")))
        self.assertFalse(_is_network_offline_error(ValueError("bad arg")))
        mixed = ExceptionGroup("mixed", [socket.gaierror(11001, "dns"), ValueError("other")])
        self.assertFalse(_is_network_offline_error(mixed))


class TestUIStateDeduplication(unittest.TestCase):
    def test_consecutive_identical_set_state_suppressed(self):
        ui = HeadlessSessionUI()
        ui.set_state = MagicMock()
        engine = LiveSessionEngine(ui=ui)

        engine._ui("set_state", "THINKING")
        engine._ui("set_state", "THINKING")
        engine._ui("set_state", "LISTENING")
        engine._ui("set_state", "LISTENING")
        engine._ui("set_state", "THINKING")

        calls = [call.args[0] for call in ui.set_state.call_args_list]
        self.assertEqual(calls, ["THINKING", "LISTENING", "THINKING"])


class TestSileroVADDefaults(unittest.TestCase):
    def test_expanded_preroll_and_hangover(self):
        self.assertEqual(speech_vad._PRE_ROLL_CHUNKS, 4)
        self.assertEqual(speech_vad._HANGOVER_CHUNKS, 6)


class TestLiveConnectionAndLogging(unittest.TestCase):
    def test_connect_live_websocket_fails_fast_on_gaierror(self):
        ui = HeadlessSessionUI()
        ui.set_state = MagicMock()
        ui.write_log = MagicMock()
        engine = LiveSessionEngine(ui=ui)

        connect_attempts = 0

        @asynccontextmanager
        async def failing_connect(**kwargs):
            nonlocal connect_attempts
            connect_attempts += 1
            raise socket.gaierror(11001, "getaddrinfo failed")
            yield  # pragma: no cover

        fake_client = MagicMock()
        fake_client.aio.live.connect = failing_connect
        fake_client.aio.aclose = MagicMock(return_value=asyncio.sleep(0))
        fake_client.close = MagicMock()

        async def run_test():
            with (
                patch("speech.frontend_engine.resolve_gemini_api_key", return_value="test-key"),
                patch("speech.frontend_engine.genai.Client", return_value=fake_client),
            ):
                cfg = engine.build_live_connect_config(model="gemini-3.8-live")
                with self.assertRaises(socket.gaierror):
                    async with engine.connect_live_websocket("gemini-3.8-live", cfg):
                        pass

        asyncio.run(run_test())
        # Must fail fast on first model without walking the 6-model ladder
        self.assertEqual(connect_attempts, 1)

    def test_run_live_session_logs_only_fresh_connections_and_reconnecting_state(self):
        ui = HeadlessSessionUI()
        ui.set_state = MagicMock()
        ui.write_log = MagicMock()
        engine = LiveSessionEngine(ui=ui)
        engine._briefing_sent = True

        session_calls = 0

        @asynccontextmanager
        async def fake_connect(model, config):
            nonlocal session_calls
            session_calls += 1
            engine._active_model = model
            # First connection is fresh; second is resumed
            engine._connection_was_resumed = (session_calls == 2)
            fake_session = MagicMock()
            yield fake_session

        async def fake_worker(*args, **kwargs):
            if session_calls == 1:
                raise socket.gaierror(11001, "getaddrinfo failed")
            engine._running = False

        async def run_test():
            with (
                patch.object(engine, "connect_live_websocket", side_effect=fake_connect),
                patch.object(engine, "_restore_conversation", return_value=asyncio.sleep(0)),
                patch.object(engine, "stream_audio_upstream", side_effect=fake_worker),
                patch.object(engine, "capture_microphone_audio", side_effect=fake_worker),
                patch.object(engine, "process_live_server_events", side_effect=fake_worker),
                patch.object(engine, "render_speaker_playback", side_effect=fake_worker),
                patch.object(engine, "monitor_stream_stall_watchdog", side_effect=fake_worker),
                patch.object(engine, "monitor_reconnection_trigger", side_effect=fake_worker),
                patch.object(engine, "monitor_inactivity_sleep_cycle", side_effect=fake_worker),
                patch.object(engine, "monitor_system_health", side_effect=fake_worker),
                patch.object(engine, "monitor_visual_frames", side_effect=fake_worker),
                patch.object(engine, "monitor_background_services", side_effect=fake_worker),
                patch.object(engine, "evaluate_proactive_assistance", side_effect=fake_worker),
                patch.object(engine, "relay_companion_device_audio", side_effect=fake_worker),
                patch.object(engine, "process_remote_dashboard_commands", side_effect=fake_worker),
                patch.object(engine, "persist_session_summary", return_value=asyncio.sleep(0)),
                patch("speech.frontend_engine.asyncio.sleep", return_value=None),
            ):
                await engine.run_live_session()

        asyncio.run(run_test())

        states = [call.args[0] for call in ui.set_state.call_args_list]
        logs = [call.args[0] for call in ui.write_log.call_args_list]

        # Must never emit THINKING while establishing a connection
        self.assertNotIn("THINKING", states)
        self.assertIn("RECONNECTING", states)
        # Fresh connection logged once; resumed connection NOT logged as Connected
        connected_logs = [m for m in logs if m.startswith("SYS: Connected to ")]
        self.assertEqual(len(connected_logs), 1)
        # Network outage logged cleanly without ERR traceback
        self.assertIn("SYS: Reconnecting (network unreachable)...", logs)
        self.assertFalse(any(m.startswith("ERR: Live session failed") for m in logs))


if __name__ == "__main__":
    unittest.main()

