# A.Y.U. 3D Model Lip-Synchronization System

## Overview
This package integrates the complete 3D model lip-synchronization logic from `Mark-LVI` and the robotic face & conduit texture placement logic from `Z:\AGI\Luna\assets\jarvis_face`.

## Model & Texture Specifications
- **Model**: `Z:\A.Y.U.bkp\face\model.glb`
  - Mesh Nodes: `Face_Node` (`Face_MediaPipe`), `Hood_Node` (`Hood_Cloak`), `Eyes_Node` (`Eyeballs`).
  - Morph Targets (8 total):
    1. `jawOpen`: Jaw rotation/opening [0.0..1.0]
    2. `viseme_aa`: Open vowel /a/ [0.0..1.0]
    3. `viseme_I`: Spread lip vowel /i/, /e/ [0.0..1.0]
    4. `viseme_O`: Rounded lip vowel /o/, /u/ [0.0..1.0]
    5. `browLift`: Eyebrow raise driven by syllable emphasis [0.0..1.0]
    6. `eyeBlink`: Natural autonomous and expressive blinking [0.0..1.0]
    7. `eyeBlinkLeft`: Left eyelid blink [0.0..1.0]
    8. `eyeBlinkRight`: Right eyelid blink [0.0..1.0]
- **Textures**: Located in `Z:\A.Y.U.bkp\face\` (and `textures/`):
  - `robotic_face_texture.jpg`: UV-mapped to Face_MediaPipe (`flipY = false`, `sRGBEncoding`).
  - `robotic_conduits_mask.png`: Multi-channel glow conduit shader mask (`flipY = false`).
  - `cyber_eye_green.png` & `cyber_eye_red.png`: Real-time speech blending shader for cybernetic eyes.

## Lip-Sync Engine (from Mark-LVI)
All lip-sync logic is ported strictly from `Mark-LVI`:
- **Phonetics & Visemes**:
  - Latin reduction, Unicode accent stripping, Cyrillic & Greek transliterations (`to_latin`).
  - Digraph handling (`_DIGRAPH`) and script coverage verification (`coverage`).
  - Multimodal viseme stream blending text phonemes with 50 Hz spectral audio formants (`VisemeStream`).
- **Spectral Formant Analysis**:
  - 20 ms frames (1024-sample Hanning window, 480-sample hop at 24 kHz).
  - Formant ratio analysis: F1 (openness) and F2 (lip spread / rounding), with fricative hiss suppression.
- **Asymmetric Dynamics & Exponential Smoothing**:
  - `_TAU_OPEN = 0.022 s`: Jaw opening rate.
  - `_TAU_SHUT = 0.012 s`: Mid-word stop consonant closure rate (-20 dB closure detection).
  - `_TAU_REST = 0.055 s`: Settling rate after speech ends.
  - `_TAU_SHAPE = 0.018 s`: Viseme openness tracking.
  - `_TAU_WIDE = 0.030 s`: Lip width tracking.
- **Continuous Timeline Batching**:
  - `push_visemes(frames, hop, at)` merges audio chunks seamlessly to prevent chunk-boundary glitches.

## Codebase Integration
- `face.ModelLipSync`: Core model lipsync engine.
- `face.VisemeStream`: Multimodal text/audio queue.
- `face.Face3DWidget`: PySide6 widget wrapping the 3D model with WebGL shaders.
- `face.FaceServer`: Lightweight local HTTP server avoiding CORS and file protocol constraints.
- `speech.live_session_main`: Receives Gemini Live audio/transcripts and drives real-time face animation.
