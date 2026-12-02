"""
Integration tests for FaceServer, Face3DWidget, and LiveSession integration.
"""

import unittest
import numpy as np

from face import (
    Face3DWidget,
    FaceServer,
    ModelLipSync,
    VisemeStream,
    get_face_server,
)
from speech.live_session_main import HeadlessSessionUI


class TestFaceIntegration(unittest.TestCase):
    def test_face_server(self):
        server = FaceServer()
        port = server.start()
        self.assertGreater(port, 0)
        url = server.get_url("face_renderer.html")
        self.assertTrue(url.startswith(f"http://127.0.0.1:{port}/face_renderer.html"))
        server.stop()

    def test_face_widget_protocol_compatibility(self):
        # Face3DWidget should implement UIProtocol methods
        widget = Face3DWidget()
        self.assertTrue(hasattr(widget, "update_mouth"))
        self.assertTrue(hasattr(widget, "push_visemes"))
        self.assertTrue(hasattr(widget, "feed_text"))
        self.assertTrue(hasattr(widget, "set_audio_level"))
        self.assertTrue(hasattr(widget, "set_state"))

        widget.feed_text("Testing speech")
        widget.set_state("SPEAKING")
        widget.update_mouth(0.7, 0.4)

        weights = widget.lipsync.get_morph_weights()
        self.assertGreater(weights["jawOpen"], 0.0)
        self.assertGreater(weights["viseme_aa"], 0.0)

    def test_headless_ui_compatibility(self):
        ui = HeadlessSessionUI()
        self.assertTrue(hasattr(ui, "update_mouth"))
        self.assertTrue(hasattr(ui, "push_visemes"))
        self.assertTrue(hasattr(ui, "feed_text"))

        # Should not raise
        ui.feed_text("Hello")
        ui.update_mouth(0.5, 0.2)
        ui.push_visemes([(0.5, 0.6, 0.1)], 0.02, 0.0)

    def test_live_mic_tester_adapter_lipsync(self):
        from scripts.live_mic_tester import QtSessionUIAdapter

        adapter = QtSessionUIAdapter()
        widget = Face3DWidget()

        # Connect adapter signals to widget slots
        adapter.visemes_pushed.connect(widget.push_visemes)
        adapter.mouth_updated.connect(widget.update_mouth)
        adapter.text_fed.connect(widget.feed_text)
        adapter.state_changed.connect(widget.set_state)
        adapter.audio_level_changed.connect(widget.set_audio_level)

        # Simulate Gemini outputting transcript and speaking
        adapter.feed_text("Greetings! I am ready.")
        adapter.set_state("SPEAKING")
        adapter.push_visemes([(0.8, 0.85, 0.25)], 0.02, 0.0)
        adapter.update_mouth(0.85, 0.25)

        # Step lipsync
        weights = widget.lipsync.step(dt=0.02, speaking=True)
        self.assertGreater(weights["jawOpen"], 0.0)
        self.assertGreater(weights["viseme_aa"], 0.0)

    def test_live_stream_playback_cursor_and_session_reset(self):
        from scripts.live_mic_tester import QtSessionUIAdapter
        from speech.live_session_main import LiveSessionEngine

        adapter = QtSessionUIAdapter()
        widget = Face3DWidget()
        adapter.session_reset.connect(widget.reset)

        engine = LiveSessionEngine(ui=adapter)
        self.assertEqual(engine._play_cursor, 0.0)

        # Set fake speaking state
        widget.set_state("SPEAKING")
        widget.update_mouth(0.8, 0.2)
        self.assertTrue(widget._speaking)

        # Interrupt playback
        engine.interrupt_playback()
        self.assertEqual(engine._play_cursor, 0.0)
        self.assertFalse(widget._speaking)
        self.assertEqual(widget.lipsync._mouth, 0.0)


if __name__ == "__main__":
    unittest.main()
