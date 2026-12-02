"""
Unit tests validating model.glb glTF structure, texture assets presence,
and texture placement shader logic in face_renderer.html.
"""

import json
from pathlib import Path
import unittest


class TestFaceAssetsAndTextures(unittest.TestCase):
    def setUp(self):
        _root = Path(__file__).resolve().parent.parent
        self.face_dir = _root / "src" / "face" if (_root / "src" / "face").exists() else _root / "face"

    def test_model_glb_structure(self):
        model_path = self.face_dir / "model.glb"
        self.assertTrue(model_path.exists(), "model.glb must exist in face folder")
        self.assertGreater(model_path.stat().st_size, 10_000_000)

        # Inspect glTF JSON chunk
        with open(model_path, "rb") as f:
            magic = f.read(4)
            self.assertEqual(magic, b"glTF")
            f.read(8)  # version, length
            chunk_len = int.from_bytes(f.read(4), "little")
            chunk_type = f.read(4)
            self.assertEqual(chunk_type, b"JSON")
            data = json.loads(f.read(chunk_len).decode("utf-8"))

        mesh_names = [m.get("name") for m in data.get("meshes", [])]
        self.assertIn("Face_MediaPipe", mesh_names)
        self.assertIn("Hood_Cloak", mesh_names)
        self.assertIn("Eyeballs", mesh_names)

        # Verify morph target names on Face_MediaPipe
        face_mesh = [m for m in data.get("meshes", []) if m.get("name") == "Face_MediaPipe"][0]
        target_names = face_mesh.get("extras", {}).get("targetNames", [])
        expected_targets = [
            "eyeBlinkLeft",
            "eyeBlinkRight",
            "eyeBlink",
            "jawOpen",
            "viseme_aa",
            "viseme_O",
            "viseme_I",
            "browLift",
        ]
        self.assertEqual(target_names, expected_targets)

    def test_textures_presence(self):
        # Textures in root or textures/ folder
        refactored_textures = [
            "face_texture.jpg",
            "greeneye.png",
            "redeye.png",
            "conduits_mask.png",
        ]
        textures_folder = self.face_dir / "textures"
        for tex in refactored_textures:
            tex_path = textures_folder / tex
            self.assertTrue(tex_path.exists(), f"Refactored texture {tex} must exist in {textures_folder}")
            self.assertGreater(tex_path.stat().st_size, 1000)

    def test_vendor_threejs_scripts(self):
        vendor_dir = self.face_dir / "vendor"
        self.assertTrue(vendor_dir.exists())
        self.assertTrue((vendor_dir / "three.min.js").exists())
        self.assertTrue((vendor_dir / "GLTFLoader.js").exists())
        self.assertTrue((vendor_dir / "OrbitControls.js").exists())
        self.assertTrue((vendor_dir / "mouth_rig_57.js").exists())

    def test_texture_placement_logic_in_html(self):
        html_path = self.face_dir / "face_renderer.html"
        self.assertTrue(html_path.exists())
        content = html_path.read_text(encoding="utf-8")

        # Must have texture placement logic from jarvis_face:
        self.assertIn("robotic_face_texture.jpg", content)
        self.assertIn("robotic_conduits_mask.png", content)
        self.assertIn("cyber_eye_green.png", content)
        self.assertIn("cyber_eye_red.png", content)
        self.assertIn("flipY = false", content)
        self.assertIn("sRGBEncoding", content)
        self.assertIn("setupFaceConduitShader", content)
        self.assertIn("setupCyberEyeMaterial", content)
        self.assertIn("createIndividualEyeMeshes", content)
        self.assertIn("setupHoodNeckDeformation", content)

        # MUST NOT contain any jarvis_face audio lipsync scheduling logic
        self.assertNotIn("lipsync.js", content)
        self.assertNotIn("computeAutocorrelation", content)
        self.assertNotIn("computeCoef", content)
        self.assertNotIn("Durbin-Levinson", content)

        # Verifies Option A: MediaPipe 57-Shape Blendshape Rig library is present
        self.assertIn("mouth_rig_57.js", content)

        # Must contain Mark-LVI lipsync timing constants
        self.assertIn("TAU_OPEN = 0.022", content)
        self.assertIn("TAU_SHUT = 0.012", content)
        self.assertIn("TAU_REST = 0.055", content)
        self.assertIn("CLOSE_FRAC = 0.10", content)


if __name__ == "__main__":
    unittest.main()
