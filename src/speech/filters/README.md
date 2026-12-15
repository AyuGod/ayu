# Speech Addressee & Speaker Filtering (`src/speech/filters`)

This package implements A.Y.U.'s **two-gate voice attention & speaker security pipeline** for an always-on, full-duplex microphone in a real room (supporting **English, Hindi, and Romanized Hinglish**).

---

## 1. How Everything Works

```mermaid
flowchart TD
    M["16 kHz Mic Audio + Silero VAD"] --> G0["Gate1-PreRoll (frontend_engine.py)"]
    G0 -->|"0.85s / 1.5s / 0.30s on end"| SV["Gate 1: SpeakerVerifier (CAM++ + AS-Norm + QMF)"]
    SV -->|"Reject (non-owner / TV)"| DROP["Drop locally (0 bytes sent to cloud)"]
    SV -->|"Match (Boss)"| CLOUD["Stream buffered audio to Gemini Live"]
    CLOUD -->|"Turn boundary + transcript"| G2["Gate 2: SpeechAddresseePipeline"]
    G2 -->|"Current: Heuristic + E5 + SoftCues + Arbiter"| DEC{"RESPOND / OFFER_CONFIRMATION / SILENCE"}
    G2 -->|"Shadow / Log-Only"| NN["nn.py (TurnTelemetryLogger + AddresseeRuntime)"]
```

### Gate 1 — **Who is speaking?** ([`speaker_verifier.py`](speaker_verifier.py) & [`../frontend_engine.py`](../frontend_engine.py))
1. **Local Pre-Roll Gate (`Gate1-PreRoll`):** `LiveSessionEngine._forward_audio_chunk()` buffers mic audio locally and checks `SpeakerVerifier` at `0.85s` and `1.5s` (or `0.30s` on short speech end) **before** streaming to Gemini Live. Non-owner voices and TV audio are dropped locally with `0 bytes` sent to the cloud.
2. **CAM++ 512-d Neural Embeddings:** Extracts 80-bin Kaldi log-mel filterbank features after single-pass Silero VAD silence trimming and runs `voxceleb_CAM2B_LM.onnx`.
3. **Frozen EMA by Default:** `allow_ema_adaptation=False` prevents live turns from drifting `.voiceprints/Boss.npz`.
4. **Symmetric AS-Norm (`speaker_z`):** Compares raw centroid cosine similarity against the top-20 closest speakers in `.voiceprints/cohort_embeddings.npz`.
5. **Quality Measure Function (`QmfScorer`):** Fuses `[cosine_sim, speaker_z, log1p(voiced_duration_s), snr_db / 20.0]` into a calibrated probability `p_owner` (`>= 0.65`) with duration-aware cosine floors (`0.45` for `>= 1.2s`, `0.34` for `< 1.2s`). When no cohort is loaded, falls back to duration/SNR-adjusted cosine thresholding.
6. **Background Purity Check:** `analyze_speaker_purity()` checks `0.8s` sliding windows to catch a second person talking mid-turn (`bg_voice_detected`).

### Gate 2 — **Talking to A.Y.U. or a third person?**
1. **Current Live Decision ([`__init__.py`](__init__.py), [`intent_classifier.py`](intent_classifier.py), [`semantic_intent.py`](semantic_intent.py), [`soft_cues.py`](soft_cues.py), [`confirmation_arbiter.py`](confirmation_arbiter.py)):**
   - Combines `ContentIntentClassifier` (structural cues + `DynamicAddresseeModel` Naive Bayes + `SemanticAddresseeEngine` via `multilingual-e5-small`), `SoftCuesEngine` (assistant name, attention lease, `input_monitor.py` keyboard/mouse activity, interlocutor alternation), and `ConfirmationArbiter` (`RESPOND`, `OFFER_CONFIRMATION`, or `SILENCE`).
2. **Neural Gate-2 Pipeline ([`nn.py`](nn.py), [`label_gui.py`](label_gui.py)):**
   - `TurnTelemetryLogger` records **22 language-agnostic/contextual features** + **384-d E5 embedding** + **last 3 dialogue turns** + **16 kHz WAV clip** (`.telemetry/nn_turns.jsonl` & `.telemetry/clips/`) on every Gate-1-passed turn.
   - `AddresseeModel` trains a **5-MLP bagged ensemble** with **out-of-fold character n-gram & supervised E5 probes** and **temperature scaling**.

### Module Map

| File | Purpose |
| :--- | :--- |
| [`__init__.py`](__init__.py) | `SpeechAddresseePipeline` orchestrator + `nn.py` shadow/log-only hook |
| [`speaker_verifier.py`](speaker_verifier.py) | Gate 1 biometrics: CAM++ ONNX, AS-Norm, `QmfScorer`, `analyze_speaker_purity()` |
| [`confirmation_arbiter.py`](confirmation_arbiter.py) | 3-way fusion (`RESPOND`, `OFFER_CONFIRMATION`, `SILENCE`) |
| [`intent_classifier.py`](intent_classifier.py) | `ContentIntentClassifier` & `AdaptiveIntentClassifier` |
| [`semantic_intent.py`](semantic_intent.py) | `multilingual-e5-small` ONNX (`E5OnnxEmbedder` + `SemanticAddresseeEngine`) |
| [`dynamic_model.py`](dynamic_model.py) | Pure-NumPy char/word n-gram Naive Bayes & tool-domain vocabulary |
| [`soft_cues.py`](soft_cues.py) | Name mention, attention lease, workstation & interlocutor cues |
| [`input_monitor.py`](input_monitor.py) | Windows `GetLastInputInfo()` keyboard/mouse activity monitor |
| [`telemetry.py`](telemetry.py) | `addressee_events.jsonl`, `ambient_speech.jsonl`, & threshold auto-calibration |
| [`nn.py`](nn.py) | Gate-2 neural network, `TurnTelemetryLogger`, `AddresseeRuntime`, & CLI |
| [`label_gui.py`](label_gui.py) | PySide6 GUI for labeling `.telemetry/nn_turns.jsonl` & blind relabel checks |
| [`enroll_cli.py`](enroll_cli.py) | CLI for voice enrollment, verification, AS-Norm cohort, & QMF fitting |
| [`enroll_gui.py`](enroll_gui.py) | PySide6 Voice Biometrics Studio (enroll, test, cohort import, metrics) |

---

## 2. How to Set Up Your Voice (Gate 1)

### Step A — Enroll Your Voice (`Boss.npz`)
**Option 1 (GUI):**
```powershell
.\.venv\Scripts\python.exe -m src.speech.filters.enroll_gui
```
* Open **Register Voice**, enter Voice ID `Boss`, and record **5–8 varied utterances** (quiet, normal, slightly noisy, near/far, English & Hinglish).

**Option 2 (CLI):**
```powershell
.\.venv\Scripts\python.exe -m src.speech.filters.enroll_cli enroll --id Boss --samples 5 --duration 3.0
```

### Step B — Populate the AS-Norm Cohort (Recommended)
Record **15–30 non-owner clips** (TV, YouTube, other people) through your actual mic so `speaker_z` normalizes room/mic acoustics:
* **In GUI:** Test another voice/TV in **Test Verification**, then click **"Add Last Test Clip to AS-Norm Cohort (Non-Owner)"** (or import a folder via **Calibration & Telemetry → Import AS-Norm Cohort Folder...**).
* **In CLI:**
  ```powershell
  .\.venv\Scripts\python.exe -m src.speech.filters.enroll_cli cohort-record --count 20 --duration 2.5
  # or from a folder of .wav/.npy files:
  .\.venv\Scripts\python.exe -m src.speech.filters.enroll_cli cohort-import --dir path\to\non_owner_clips
  ```
  *(Note: `add_cohort_sample()` automatically rejects clips matching `Boss` and deduplicates near-identical clips.)*

### Step C — Optional: Fit QMF Weights to Your Mic
Once you have folders of labeled owner clips and impostor clips:
```powershell
.\.venv\Scripts\python.exe -m src.speech.filters.enroll_cli qmf-fit --owner-dir path\to\owner_wavs --impostor-dir path\to\impostor_wavs --voice-id Boss
```
This saves `.voiceprints/qmf_weights.json` and prints accuracy, FAR, and FRR.

---

## 3. How to Train the Gate-2 Neural Network (`nn.py`)

### Step 1 — Collect Real Turns (`log_only` mode)
Just use A.Y.U. normally. Every Gate-1-passed turn automatically logs its 22 features, 384-d E5 embedding, last 3 turns, and 16 kHz WAV clip to `src/speech/filters/.telemetry/nn_turns.jsonl` and `.telemetry/clips/`.

Verify log integrity anytime:
```powershell
.\.venv\Scripts\python.exe -m src.speech.filters.nn verify-log --log src/speech/filters/.telemetry/nn_turns.jsonl
```

### Step 2 — Label Turns with `label_gui.py`
Label **1,500+ turns** (ideally 3,000+) across varied room situations (alone, TV on, family/friends talking, Hinglish, short follow-ups):
```powershell
.\.venv\Scripts\python.exe -m src.speech.filters.label_gui --in src/speech/filters/.telemetry/nn_turns.jsonl --out src/speech/filters/.telemetry/labeled_turns.jsonl
```
* **Keyboard shortcuts:** `1` = `TO_AI`, `2` = `TO_HUMAN`, `3` = `UNSURE`, `Space` = Replay WAV, `S` = Skip, `Z` / `Backspace` = Undo.
* **Quality check (Cohen's $\kappa \ge 0.80$):** Blindly relabel 100 random turns:
  ```powershell
  .\.venv\Scripts\python.exe -m src.speech.filters.label_gui --in src/speech/filters/.telemetry/labeled_turns.jsonl --out src/speech/filters/.telemetry/relabel_pass2.jsonl --relabel-sample 100
  ```

### Step 3 — Train `addressee_model.npz`
```powershell
.\.venv\Scripts\python.exe -m src.speech.filters.nn train --data src/speech/filters/.telemetry/labeled_turns.jsonl --out src/speech/filters/.telemetry/addressee_model.npz
```
When `.telemetry/addressee_model.npz` exists, `SpeechAddresseePipeline` automatically loads it in **`shadow` mode** on startup (predicts and logs `disagreed` alongside the old arbiter without changing live behavior).

### Step 4 — Evaluate Shadow Mode & Graduate
After 1–2 weeks in shadow mode, label disagreements and check if `nn.py` beats the old arbiter:
```powershell
.\.venv\Scripts\python.exe -m src.speech.filters.nn shadow --data src/speech/filters/.telemetry/labeled_turns.jsonl
```
Rollout modes supported by `AddresseeRuntime`: `log_only` → `shadow` → `confirm_only` → `full` (plus `wake_word_only` kill switch).

---

## 4. All CLI Flags & Configuration Reference

### A. `enroll_cli.py` (`python -m src.speech.filters.enroll_cli <subcommand>`)

| Subcommand | Flags | Description |
| :--- | :--- | :--- |
| `enroll` | `--id` *(required)*, `--samples` *(default `5`)*, `--duration` *(default `3.0`)* | Record & enroll a voiceprint |
| `list` | *(none)* | List all enrolled voices & thresholds |
| `test` | `--duration` *(default `3.0`)* | Record a test clip & print match / similarity / QMF |
| `remove` | `--id` *(required)* | Delete a specific voiceprint |
| `reset` | *(none)* | Delete all enrolled voiceprints |
| `calibrate` | *(none)* | Print telemetry & calibration metrics |
| `cohort-import` | `--dir` *(required)*, `--chunk-s` *(default `2.5`)* | Import `.wav`/`.npy` non-owner clips into AS-Norm cohort |
| `cohort-record` | `--count` *(default `10`)*, `--duration` *(default `2.5`)* | Record non-owner/TV clips into AS-Norm cohort |
| `qmf-fit` | `--owner-dir` *(req)*, `--impostor-dir` *(req)*, `--voice-id` *(default `Boss`)* | Fit `.voiceprints/qmf_weights.json` |
| `gui` | *(none)* | Launch `enroll_gui.py` |

### B. `label_gui.py` (`python -m src.speech.filters.label_gui` or `python src/speech/filters/label_gui.py`)

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--in` | *(required)* | Input JSONL (e.g. `.telemetry/nn_turns.jsonl`) |
| `--out` | *(required)* | Output labeled JSONL |
| `--relabel-sample` | `0` | Sample N already-labeled turns blindly to compute Cohen's $\kappa$ |
| `--seed` | `42` | Random seed for blind relabel sampling |

### C. `nn.py` (`python -m src.speech.filters.nn <subcommand>`)

| Subcommand | Flags & Defaults | Description |
| :--- | :--- | :--- |
| `gradcheck` | *(none)* | Numerical finite-difference backprop check |
| `demo` | `--n` (`6000`), `--seed` (`0`), `--members` (`5`), `--out` (`""`) | Synthetic benchmark & smoke test |
| `verify-log` | `--log` *(required)* | Verify all logged turns reconstruct identical 22-dim vectors |
| `train` | `--data` *(req)*, `--out` (`addressee_model.npz`), `--members` (`5`), `--hidden` (`"64,32"`), `--dropout` (`0.15`), `--wd` (`1e-3`), `--lr` (`3e-3`), `--epochs` (`400`), `--patience` (`40`), `--no-ngram`, `--no-e5`, `--seed` (`0`), `--max-far` (`0.02`), `--max-frr` (`0.03`) | Train linear baseline + 5-MLP ensemble + temperature calibration |
| `eval` | `--model` *(req)*, `--data` *(req)*, `--compare` (`""`) | Evaluate model on test JSONL (optional rollback comparison) |
| `predict` | `--model` *(req)*, `--json` *(req)*, `--transcript` (`""`) | Single-turn prediction from JSON feature dict |
| `kappa` | `file_a` `file_b` *(positional)* | Compute Cohen's $\kappa$ between two labeled JSONL files |
| `shadow` | `--data` *(req)* | Compare `nn_decision` vs `old_arbiter_decision` on disagreements |

### D. Runtime Settings & Thresholds
* **Settings (`src/core/settings.py` → `.config/config/ai/settings.json` under `speech_filters`):**
  * `addressee_gate_enabled` (`true`) — Master switch for the addressee gate & pre-roll buffer
  * `speaker_verification_enabled` (`true`) — Enable biometric Gate 1
  * `wake_word_enabled` (`true`) — Enable local wake-word detector
  * `semantic_zero_keyword_mode` (`true`) — Use `multilingual-e5-small` + NLI instead of static word lists
  * `nn_telemetry_save_audio` (`true`) — Save 16 kHz WAV clips to `.telemetry/clips/` for `label_gui.py`
  * `nn_telemetry_max_clips` (`500`, `0` = unlimited) — Max WAV clips retained in `.telemetry/clips/`
* **Thresholds (`src/core/thresholds.py` → `.config/config/ai/thresholds.json` under `speech_filters`):**
  * `default_speaker_similarity_threshold` (`0.50`)
  * `arbiter_high_threshold` (`0.75`) / `arbiter_low_threshold` (`0.45`) *(note: overridden by `.telemetry/arbiter_thresholds.json` if present)*
