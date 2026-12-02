"""
Unit tests for Viseme & Phonetic extraction logic.
"""

import unittest
import numpy as np

from face.lypsyn.viseme import (
    VISEMES,
    _DUR,
    VisemeStream,
    calculate_pcm_loudness,
    calculate_phonetic_coverage,
    convert_text_to_visemes,
    extract_spectral_formant_visemes,
    normalize_to_latin,
)


class TestVisemeExtraction(unittest.TestCase):
    def test_latin_normalization(self):
        self.assertEqual(normalize_to_latin("hello"), "hello")
        self.assertEqual(normalize_to_latin("HÉLLÖ"), "hello")
        self.assertEqual(normalize_to_latin("привет"), "privet")  # Cyrillic
        self.assertEqual(normalize_to_latin("γεια"), "geia")        # Greek translit
        self.assertEqual(normalize_to_latin("नमस्ते"), "nmste")   # Devanagari / Hindi consonant-vowel string
        self.assertEqual(normalize_to_latin(""), "")

    def test_coverage(self):
        self.assertGreater(calculate_phonetic_coverage("Hello World"), 0.9)
        self.assertGreater(calculate_phonetic_coverage("Café français"), 0.9)
        self.assertGreater(calculate_phonetic_coverage("स्केपिंग कर सकता हूँ"), 0.8)  # Hindi coverage
        self.assertLess(calculate_phonetic_coverage("你好世界"), 0.1)

    def test_text_to_visemes(self):
        seq = convert_text_to_visemes("Hello world!")
        self.assertTrue(len(seq) > 0)
        # Should contain valid viseme codes
        for code, dur in seq:
            self.assertIn(code, VISEMES)
            self.assertGreater(dur, 0.0)

        # Test Hindi text conversion produces valid viseme sequence
        hindi_seq = convert_text_to_visemes("स्केपिंग कर सकता हूँ क्या आप किसी विशिष्ट कार्य")
        self.assertGreater(len(hindi_seq), 10)
        for code, dur in hindi_seq:
            self.assertIn(code, VISEMES)
            self.assertGreater(dur, 0.0)

    def test_digraphs(self):
        seq = convert_text_to_visemes("ship")
        # 'sh' is mapped to 'S'
        self.assertEqual(seq[0][0], "S")

    def test_viseme_stream_multimodal(self):
        stream = VisemeStream()
        stream.enqueue_text_visemes("Hello Assistant")
        self.assertGreater(stream.pending, 0)

        # Mock audio: 5 frames of (level, openness, width)
        audio = [
            (0.5, 0.8, 0.2),
            (0.6, 0.7, -0.3),
            (0.0, 0.0, 0.0),  # Silence
            (0.4, 0.5, 0.1),
            (0.7, 0.9, 0.0),
        ]
        frames = stream.generate_blended_frames(audio, hop=0.02)
        self.assertEqual(len(frames), 5)
        self.assertEqual(frames[2], (0.0, 0.0, 0.0))  # Silence preserved

        stream.reset_viseme_queue()
        self.assertEqual(stream.pending, 0)

    def test_spectral_viseme_extraction(self):
        # Generate 200 ms of 24 kHz audio sine wave
        sr = 24000
        t = np.linspace(0, 0.2, int(sr * 0.2), endpoint=False)
        audio = (np.sin(2 * np.pi * 700 * t) * 10000).astype(np.int16)

        frames = extract_spectral_formant_visemes(audio, sr)
        self.assertTrue(len(frames) > 0)
        for level, openness, width in frames:
            self.assertTrue(0.0 <= level <= 1.0)
            self.assertTrue(0.0 <= openness <= 1.0)
            self.assertTrue(-1.0 <= width <= 1.0)


if __name__ == "__main__":
    unittest.main()
