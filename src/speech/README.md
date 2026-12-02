# Speech & Gemini Live Engine Architecture

This directory houses the multimodal voice processing pipeline and the **Gemini Live API** client interface. All modules are structured with clear separation between audio I/O, DSP echo discrimination, viseme mapping, and model gateway routing.

---

## Architecture & Subsystems

### 1. Model Gateway & Live Failovers ([`gemini.py`](file:///Z:/A.Y.U.bkp/speech/gemini.py))
* **Model Tiering**: Supports `FAST`, `SMART`, and `SEARCH` tiers with failover ladders.
* **Live WebSocket Integration**: Provides one-shot transient session invocation (`_live_turn`) via `aio.live.connect` with audio-in and output transcription.
* **Fault Tolerance**: Automatic error classification (`429` quota exhaustion, `503`/`504` backend saturation) with exponential backoff and cooling periods.
* **Concurrency Guard**: Bounded semaphore (`_LIVE_SLOTS = 3`) preventing secondary generation tasks from exhausting connection bandwidth.

### 2. Full-Duplex Live Streaming Engine ([`live_session_main.py`](file:///Z:/A.Y.U.bkp/speech/live_session_main.py))
* **`LiveSessionEngine`**: Manages end-to-end WebSocket connection lifecycles, reconnect backoffs, and stream state machines.
* **`LiveConnectConfig` Specification**:
  * Audio modality enforcement (`response_modalities=["AUDIO"]`)
  * Low-latency input/output transcriptions (`output_audio_transcription`, `input_audio_transcription`)
  * Adaptive speech activity detection (`AutomaticActivityDetection` silence and prefix padding)
  * Sliding-window compression (`SlidingWindow`) and session resumption token tracking (`SessionResumptionConfig`)
* **Concurrent Audio Pipelines**:
  * Ingestion: 16 kHz PCM microphone stream delivered via `send_realtime_input`
  * Egress: 24 kHz raw audio chunk playback with non-blocking queue buffers

### 3. Hardware & Audio Stream Normalization
* **[`audio_devices.py`](file:///Z:/A.Y.U.bkp/speech/audio_devices.py)**:
  * Hardware endpoint discovery, host API deduplication (DirectSound, MME, WASAPI, Core Audio, PulseAudio), and automated transport health verification.
* **[`audio_formats.py`](file:///Z:/A.Y.U.bkp/speech/audio_formats.py)**:
  * Format normalization between capture rate (`16,000 Hz`) and playback rate (`24,000 Hz`).
  * Fast float32 / int16 PCM quantization, channel downmixing, and RIFF container utilities.

### 4. Acoustic DSP & Multimodal Lip-Sync
* **[`echo.py`](file:///Z:/A.Y.U.bkp/speech/echo.py)**:
  * `EchoGuard`: Content-based spectral sub-band subtraction for discriminating near-end speaker activity from audio playback tails.
* **[`face/lypsyn/viseme.py`](file:///Z:/A.Y.U.bkp/face/lypsyn/viseme.py)**:
  * `VisemeStream`: Multimodal lip-sync engine interpolating text phonemes with real-time audio spectral formants.

### 5. System Prompt Protocol ([`prompt.txt`](file:///Z:/A.Y.U.bkp/speech/prompt.txt))
* Defines operational boundaries, persona standards, untrusted data isolation markers (`<<<UNTRUSTED>>>`), and system event tags (`[TOOL_STARTING]`, `[CONFIRMATION_PENDING]`, `[SYSTEM_ALERT]`).
