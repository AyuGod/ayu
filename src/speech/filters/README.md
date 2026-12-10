# Speech Addressee & Speaker Filtering (`src/speech/filters`)

## 1. What We Are Trying to Achieve

A.Y.U. runs an **always-on, full-duplex voice assistant** (via `LiveSessionEngine` in [`../frontend_engine.py`](../frontend_engine.py)). Because the microphone is open in a real room—where other people may speak, media/TV audio may play, and the user frequently talks to family/friends in **English, Hindi, and Romanized Hinglish**—this module must solve **two hard gates** before A.Y.U. responds or executes tools:

1. **Speaker Ownership (Who is speaking?)**
   - Accept speech **only** from enrolled authorized speaker(s) (e.g., `Boss` in `.voiceprints/`).
   - Strictly reject unenrolled voices (roommates, family, background speakers, TV/YouTube audio) and mixed/overlapping turns where a second speaker chimes in.
2. **Addressee Detection (Are they talking to A.Y.U. or to a third person?)**
   - Distinguish **device-directed speech** (commands, queries, follow-ups meant for A.Y.U.) from **human-directed speech** (talking to someone else in the room, phone calls, thinking aloud), **even when spoken by the enrolled user**.
   - Avoid both failure modes:
     - **False Accept (Interruption):** A.Y.U. butts into a human conversation.
     - **False Reject (Ignored):** A.Y.U. ignores a legitimate request from the owner.

---

## 2. Current Architecture (5-Pillar Pipeline)

All components are orchestrated by `SpeechAddresseePipeline` in [`__init__.py`](__init__.py) and invoked at turn boundaries by `LiveSessionEngine._evaluate_addressee_turn()` in [`../frontend_engine.py`](../frontend_engine.py).

| Pillar | Module | Role |
| :--- | :--- | :--- |
| **0. Fast Gates** | [`__init__.py`](__init__.py) | Wake-word bypass (`RESPOND` immediately) and VAD silence shield (`SILENCE` if `vad_confirmed=False`). |
| **1. Speaker Biometrics** | [`speaker_verifier.py`](speaker_verifier.py) | Extracts 512-dim embeddings via `voxceleb_CAM2B_LM.onnx` (80-bin Kaldi log-mel fbank + Silero VAD silence trimming, or CMN filterbank fallback). Compares against `.voiceprints/{voice_id}.npz` (centroid + `anchor_embedding` + `sample_embeddings` prototype bank) and runs sliding-window `analyze_speaker_purity()` for background-speaker detection. |
| **2. Soft Cues** | [`soft_cues.py`](soft_cues.py) | Adds/subtracts contextual modifiers: assistant name mention (`+0.35`), 18s conversational attention lease (`+0.25` decaying), workstation keyboard/mouse activity via [`input_monitor.py`](input_monitor.py) (`+0.15`), and rapid interlocutor alternation (`-0.30`). |
| **3. Intent & Addressee** | [`intent_classifier.py`](intent_classifier.py), [`semantic_intent.py`](semantic_intent.py), [`dynamic_model.py`](dynamic_model.py) | Combines structural cues (`?`, file paths), user-override lexicon ([`intent_classifier.map`](intent_classifier.map)), NumPy Naive Bayes (`DynamicAddresseeModel`), and `multilingual-e5-small` ONNX (`SemanticAddresseeEngine` with `TO_AI` vs `TO_HUMAN` contrastive prototypes, tool-domain index, episodic k-NN memory, and logistic head). |
| **4. Decision Arbiter** | [`confirmation_arbiter.py`](confirmation_arbiter.py) | Fuses biometrics, intent, and soft cues into a 3-way decision: `RESPOND`, `OFFER_CONFIRMATION` (silent visual pulse), or `SILENCE`. |
| **5. Telemetry & Calibration** | [`telemetry.py`](telemetry.py) | Logs turns to `.telemetry/addressee_events.jsonl`, auto-tunes arbiter thresholds (`.telemetry/arbiter_thresholds.json`), and retrains classifier/head weights from implicit/explicit feedback. |
| **Enrollment Tools** | [`enroll_cli.py`](enroll_cli.py), [`enroll_gui.py`](enroll_gui.py) | CLI and PySide6 GUI for recording voiceprints, testing similarity, and inspecting telemetry. |

---

## 3. Current Failure Modes (Why It Is Failing in Practice)

Inspection of the current code and `.telemetry/` state reveals specific structural causes behind both symptoms:

### Problem A: Other voices are detected as the enrolled user (`Boss`)
1. **Over-permissive dynamic threshold (`0.38`)**: In [`speaker_verifier.py`](speaker_verifier.py), ONNX enrollment clamps `dynamic_th` to `[0.37, 0.46]` (`min_floor=0.37`, `max_ceil=0.46`, `margin=0.19`). `.voiceprints/Boss.npz` currently has `threshold = 0.38`. Same-gender or similar-mic voices routinely score `0.38–0.50` cosine similarity on CAM++ embeddings.
2. **Prototype-bank top-2 pooling inflates impostor scores**: `verify_speaker()` computes `top2_proto` over 15 stored prototypes (including `0.65s` sub-windows) and weights it `0.65` for `<1.2s` utterances. A stranger only needs to resemble any two short vowel/phoneme slices to clear `0.38`.
3. **Self-poisoning EMA drift (`samples_count = 155`)**: `update_enrollment()` blends accepted live turns (`alpha=0.08`) into `embedding` whenever similarity `>= 0.55`. Over 155 updates, ambient noise, room reverb, and borderline false-accepts pull the centroid away from the clean anchor.
4. **18-second active-lease bypass ([`__init__.py`](__init__.py))**: While `soft_eval.lease_active` is `True` (18s after any `RESPOND`), utterances `<1.0s` get an extra `-0.06` threshold drop (down to `0.32`), and missing/short audio (`<400` samples) is auto-accepted as `is_match=True`.

### Problem B: Cannot distinguish talking to AI vs. talking to a third person
1. **"Option A" arbiter short-circuit ([`confirmation_arbiter.py`](confirmation_arbiter.py))**:
   ```python
   if clean_registered_voice and peer_penalty < 0.20 and not third_person_directed and soft_adjustment >= -0.05:
       raw_composite = max(self.high_threshold, 0.78, ...)
   ```
   When the enrolled user speaks cleanly without a second voice, **the arbiter forces `RESPOND` (`>= 0.78`) and ignores `intent_score`**, unless the classifier explicitly flags `peer_penalty >= 0.20` or `third_person_directed=True`. Telemetry confirms turns with `intent_score=0.305` and `soft=0.0` still triggered `RESPOND`.
2. **Isolated-text bi-encoder ambiguity**: `multilingual-e5-small` (`SemanticAddresseeEngine`) compares single-sentence embeddings against ~28 `TO_AI` vs ~25 `TO_HUMAN` seed sentences. Utterances like *"Check karo"*, *"Aap dekh paoge na?"*, or *"Wait a second"* are lexically identical whether spoken to a person or to an AI.
3. **Long lease + lowered arbiter thresholds**: An 18s attention lease (`lease_duration=18.0`) plus auto-calibrated `.telemetry/arbiter_thresholds.json` (`high_threshold=0.62`, `low_threshold=0.35`) keeps the assistant biased toward `RESPOND` long after a turn ends.

---

## 4. Recommended Alternative Approaches (For Redesign / Architecture Review)

If redesigning `src/speech/filters` from first principles:

1. **Speaker Verification → Cohort / AS-Norm + Streaming Window Gate**
   - **AS-Norm (Adaptive Score Normalization):** Score incoming audio against `Boss` *and* a background cohort of 20–50 negative speaker embeddings, thresholding the z-score rather than raw cosine similarity.
   - **Freeze or strictly gate voiceprint adaptation:** Disable automatic EMA drift on live turns (or require explicit user confirmation + high similarity `>= 0.75` + zero background energy).
   - **Remove lease-based biometric relaxation:** Never lower the speaker threshold or auto-verify missing audio because an attention lease is active.
2. **Addressee Detection → Context-Aware Judge + Multimodal Signals**
   - **Eliminate the `clean_registered_voice` bypass:** Speaker identity must *gate* who is allowed to command A.Y.U., never *prove* they are talking to A.Y.U.
   - **Conversation-Aware Cross-Encoder / Fast LLM Judge:** Instead of isolated E5 cosine prototypes, pass the last 3–5 dialogue turns + active app/screen context + current transcript to a fast classifier (local small LLM / cross-encoder or `FAST`-tier Gemini Flash-Lite) returning `TO_AI | TO_HUMAN | AMBIGUOUS`.
   - **Multimodal Gaze / Head-Pose Gate (Optional):** Use `mediapipe` / `opencv-python` (already in [`pyproject.toml`](../../../pyproject.toml)) to check whether the user is facing the monitor/camera vs. turned toward someone else in the room.
   - **Tighter Engagement State Machine:** Replace the 18s soft lease with a strict `IDLE → ENGAGED` (5–8s) state machine that immediately drops back to `IDLE` if a second speaker or human-directed turn is detected.

