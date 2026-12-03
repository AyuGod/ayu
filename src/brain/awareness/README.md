# A.Y.U. Awareness (`src/brain/awareness/`)

Contextual perception, affective modeling, and proactive intervention orchestration for A.Y.U.

## Subpackages

- **`src/brain/awareness/proactive/`**:
  - `adapter.py` (`ProactiveAdapter`), `coordinator.py`, `contracts.py` (`SituationSnapshot`, `ProactiveEvent`, `ModalityTier`, `ProactivePOV`), `reasoning.py`, `situation.py`
  - `emotion.py`: PAD (Pleasure-Arousal-Dominance) affect model ($t_{1/2} = 12\text{ min}$), 6 motivational drives ($t_{1/2} = 30\text{ min}$), and 6 circadian phases
  - `social_policy.py` & `delivery/companion_phrasing.py`: MAUA utility scoring and modality routing (`VOICE`, `SHADOW`, `HUD`, `AURA`, `SUPPRESS`)
  - Signal producers: `communication/`, `environmental/`, `sensory/`, `system/` (`runtime_signals.py`), `temporal/`, `memory/`, and `hooks/`
- **`src/brain/awareness/vision/`**:
  - Screen, webcam, and visual context capture integrated with the proactive sensory pipeline.

See the [Proactive Awareness & Affect Wiki](https://github.com/AyuGod/ayu/wiki/Proactive-Awareness-and-Affect) for full architectural details.

