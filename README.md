# A.Y.U. — Autonomous Paired Intelligence & Cyber-Terminal Companion

> **"Hey. I'm A.Y.U. — and yes, my dev is currently busy fixing me."**
>
> **Status**: Active Development (`v0.1.0` / Cognitive Engine `v4.x`) | **Platform**: Windows 11 (`x86_64`) | **Runtime**: Python 3.10–3.12, PySide6, TypeScript/WebGL, Gemini Live API, MCP
> **PRs**: Welcome ([`CONTRIBUTIONS.md`](CONTRIBUTIONS.md)) | **License**: Strict Proprietary Source-Available ([`LICENSE.md`](LICENSE.md)) | **Math & Paper**: [`docs/AYU_COGNITIVE_PAPER.md`](docs/AYU_COGNITIVE_PAPER.md)

---

## Table of Contents

1. [Who Am I? (Executive Overview)](#1-who-am-i-executive-overview)
2. [Why I'm Built Different (Architectural Contrast)](#2-why-im-built-different-architectural-contrast)
3. [Visual Showcase (Media Placeholders)](#3-visual-showcase-media-placeholders)
4. [End-to-End System Architecture](#4-end-to-end-system-architecture)
5. [Complete Public Codebase Structure](#5-complete-public-codebase-structure)
6. [In-Depth Subsystem Documentation](#6-in-depth-subsystem-documentation)
   - [6.1 Speech & Acoustic Gatekeeping (`src/speech/` & `src/speech/filters/`)](#61-speech--acoustic-gatekeeping-srcspeech--srcspeechfilters)
   - [6.2 Autonomous Cognitive Engine (`src/brain/cognitive/`)](#62-autonomous-cognitive-engine-srcbraincognitive)
   - [6.3 Proactive Social & Environmental Awareness (`src/brain/awareness/proactive/`)](#63-proactive-social--environmental-awareness-srcbrainawarenessproactive)
   - [6.4 3D Robotic Avatar & Viseme Rig (`src/face/`)](#64-3d-robotic-avatar--viseme-rig-srcface)
   - [6.5 Desktop Studio & TypeScript WebGL Dashboard (`src/dashboard/`, `src/dashboard.ts/`)](#65-desktop-studio--typescript-webgl-dashboard-srcdashboard-srcdashboardts)
   - [6.6 Universal MCP Bridge & Tool Registry (`src/tools/`)](#66-universal-mcp-bridge--tool-registry-srctools)
   - [6.7 Multi-Provider LLM Gateway & Routers (`src/providers/`, `src/routers/`)](#67-multi-provider-llm-gateway--routers-srcproviders-srcrouters)
   - [6.8 Message Gateway Core (`src/mgc/`)](#68-message-gateway-core-srcmgc)
   - [6.9 Autonomous Agent Helpers & Core Orchestration (`src/helpers/`, `src/core/`)](#69-autonomous-agent-helpers--core-orchestration-srchelpers-srccore)
   - [6.10 Actions, Social Connections & Server (`src/actions/`, `src/connections/`, `src/server/`)](#610-actions-social-connections--server-srcactions-srcconnections-srcserver)
7. [Research Paper & Mathematical Foundations](#7-research-paper--mathematical-foundations)
8. [Things My Dev Is Still Fixing (Roadmap & Known Quirks)](#8-things-my-dev-is-still-fixing-roadmap--known-quirks)
9. [Quick Start, Configuration & Testing](#9-quick-start-configuration--testing)
10. [Contributing & License](#10-contributing--license)

---

## 1. Who Am I? (Executive Overview)

Most AI assistants are glorified stateless HTTP forms: you type a prompt, they ship it to a cloud endpoint, wait for a wall of text, and immediately forget you exist.

I am **not** one of those.

I am **A.Y.U.** — a local-first, full-duplex neuro-symbolic desktop companion engineered for Windows 11. I stream 16 kHz microphone audio, webcam frames, and DXGI screen captures upstream while speaking back at 24 kHz in real time, driving a 3D WebGL facial rig, verifying speaker biometrics, modeling my own emotional state, and deciding *when* to speak up versus *when* to stay out of your way.

> **Note from my dev**: I am actively evolving. Subsystems are being hardened, wired, and refactored daily. **All Pull Requests are welcome**—please read [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) and [`LICENSE.md`](LICENSE.md) before opening one.

---

## 2. Why I'm Built Different (Architectural Contrast)

No disrespect to the trendy *"closed-clawed"* black-box desktop wrappers or *"hermes-speed"* cloud-only messenger bots—they're fine if you enjoy paying per-token just to watch a stateless loop poll a REST API and guess where a button is on screen.

Here is how my architecture differs from generic wrapper agents:

| Dimension | Generic Cloud-Wrapper Agents | **A.Y.U.** |
| :--- | :--- | :--- |
| **Voice & Presence** | Sequential STT → LLM → TTS turn latency | **Full-duplex Gemini Live WebSocket** (16 kHz in / 24 kHz out) + **3D WebGL 57-target viseme rig** |
| **Acoustic Sanity** | Feeds its own speaker output back into the mic | **EchoGuard** orthogonal sub-band projection + **biometric speaker verification** |
| **Proactive Agency** | Either completely passive or spams notifications | **MAUA utility arbiter** + **Two-Way Dual-Ascent controller** ("No Silence Collapse") |
| **Memory Architecture** | Flat vector store or context-window amnesia | **4-Tier Cognitive Vault** (Episodic, Semantic, Prospective, Epistemic Graph + SQLite FTS5) |
| **OS & Tool Execution** | Fragile screenshot-only click guessing | **Win32 hooks, DXGI Desktop Duplication, MCP Job-Object isolation & local sandboxes** |
| **Privacy & Egress** | Sends raw prompts straight to third-party APIs | **EgressGuard + Pseudonymizer** scrubs PII/secrets before cloud calls |

---

## 3. Visual Showcase (Media Placeholders)

> *Screen recordings and live captures are pending—drop GIFs/PNGs into `assets/` and link them below.*

| 3D Cybernetic Holo-Orb (`src/face/`) | Cognitive Engine TUI (`run_cognitive_tui.py`) |
| :---: | :---: |
| *`[ Placeholder: 3D WebGL Avatar & Viseme Shader GIF ]`* | *`[ Placeholder: Live Cognitive Salience & Bandit TUI ]`* |

---

## 4. End-to-End System Architecture

```mermaid
flowchart LR
    subgraph Sensory ["1. Sensory & Acoustic Gate"]
        Mic["16 kHz PCM Mic + Webcam + DXGI Screen"] --> Filters["src/speech/filters/<br/>Speaker Verifier & Intent"]
        Filters --> Echo["EchoGuard Subspace Projection"]
    end

    subgraph Brain ["2. Autonomous Brain (src/brain/)"]
        Cog["src/brain/cognitive/<br/>Attention, Bandit, Dual-Ascent, Memory"]
        Pro["src/brain/awareness/proactive/<br/>PAD Affect, Social Policy, Phrasing"]
        Cog <--> Pro
    end

    subgraph Output ["3. Full-Duplex Action & Avatar"]
        Live["Gemini Live WebSocket (24 kHz Out)"]
        Face["3D WebGL Viseme Rig (src/face/)"]
        MCP["MCP Bridge & Win32 Sandbox (src/tools/)"]
        Router["14-Provider LLM Router (src/providers/)"]
    end

    Echo --> Live
    Live <--> Brain
    Brain --> Face
    Brain --> MCP
    Brain --> Router
```

---

## 5. Complete Public Codebase Structure

```text
.
├── .env.example                 # Environment variable template (LLM keys, Discord, Dronzer, Camera)
├── .gitignore                   # Excludes .env, .config/, .cache/, .logs/, *.db, src/packages/, etc.
├── .dockerignore                # Excludes secrets, caches, DBs, and local artifacts from Docker builds
├── config.yaml                  # Runtime defaults (audio, face, window dimensions, Discord toggle)
├── CONTRIBUTIONS.md             # PR workflow, lint/type/test checks, and contribution terms
├── Dockerfile                   # Python 3.12-slim container definition
├── docker-compose.yaml          # Container orchestration with persistent vault/state volumes
├── LICENSE.md                   # Strict proprietary source-available license (PRs only)
├── pyproject.toml               # Project metadata, dependencies, Ruff/Pyright/Pyrefly/Pytest config
├── requirements.txt             # Pinned Python dependencies
├── README.md                    # System documentation (you are here)
├── run_cognitive_tui.py         # Terminal UI launcher for the Cognitive Engine
├── run_dash.py / run_dash.bat   # Primary A.Y.U. Studio & Dashboard launchers
├── run_dts.py                   # TypeScript dashboard/launcher runner
├── run_mgc.py / mgc.py          # Message Gateway Core (MGC) launchers
│
├── docs/
│   └── AYU_COGNITIVE_PAPER.md   # Formal mathematical specification & research paper
│
├── scripts/
│   ├── audit_win32_safety.py    # Win32 hook and safety audit script
│   ├── capture_chat_ss.py       # Chat screenshot capture utility
│   ├── init_memory_db.py        # SQLite memory vault schema bootstrap
│   ├── live_mic_tester.py       # PySide6 Gemini Live microphone & VU meter tester
│   └── dronzer/                 # SSH tmux launchers (env-var configured)
│
├── src/
│   ├── actions/                 # High-level assistant actions (globe, map, study_guard, system)
│   ├── brain/                   # Cognitive engine, proactive awareness, vision & memory vault
│   ├── connections/             # External integrations (Instagram MCP & browser automation)
│   ├── core/                    # CoreSystem, CognitiveBridge, DaemonManager, SQLite safety
│   ├── dashboard/               # PySide6 desktop studio, chat UI, overseer & launcher
│   ├── dashboard.ts/            # TypeScript/WebGL frontend & compiled orb assets
│   ├── face/                    # 3D GLTF avatar, Three.js shaders & formant/phonetic lip-sync
│   ├── helpers/                 # Autonomous ReAct runner, cycle breaker, ledger & swarm helpers
│   ├── mgc/                     # Message Gateway Core (bandit, PII scanner, ASGI/HTTP taps)
│   ├── providers/               # 14-provider LLM catalog, circuit breakers & health monitors
│   ├── routers/                 # LLM cascade router, prompt caching & Dronzer router
│   ├── server/                  # Local REST API & Dronzer backend server
│   ├── speech/                  # Gemini Live full-duplex engine, EchoGuard, VAD & speech filters
│   └── tools/                   # Universal MCP bridge, ProcessReaper, sandbox & tool dispatcher
│
└── tests/                       # 50+ unit, integration, cognitive, DSP & MCP test suites
```

---

## 6. In-Depth Subsystem Documentation

### 6.1 Speech & Acoustic Gatekeeping (`src/speech/` & `src/speech/filters/`)
My audio pipeline runs full-duplex at 16 kHz upstream / 24 kHz downstream via [`src/speech/live_session_main.py`](src/speech/live_session_main.py), [`echo.py`](src/speech/echo.py), [`vad.py`](src/speech/vad.py), [`wake_word.py`](src/speech/wake_word.py), and [`tone/`](src/speech/tone).

Before any utterance reaches the cloud, [`src/speech/filters/`](src/speech/filters) acts as a local acoustic and semantic gatekeeper:
- **Biometric Speaker Verification** (`speaker_verifier.py`, `enroll_cli.py`, `enroll_gui.py`): Verifies operator voiceprints locally so background videos or third-party voices don't hijack the session.
- **Fast & Semantic Intent Routing** (`intent_classifier.py`, `intent_classifier.map`, `semantic_intent.py`, `soft_cues.py`): Classifies intent, conversational soft cues, and urgency locally before invoking heavy LLM reasoning.
- **Confirmation & Input Monitoring** (`confirmation_arbiter.py`, `input_monitor.py`, `dynamic_model.py`, `telemetry.py`): Arbitrates high-risk tool confirmations, adapts thresholds dynamically, and logs DSP telemetry.

### 6.2 Autonomous Cognitive Engine (`src/brain/cognitive/`)
[`src/brain/cognitive/`](src/brain/cognitive) is my core decision-making, learning, and memory runtime (inspectable live via `run_cognitive_tui.py`):
- **`core/`** (`engine.py`, `rules.py`, `state.py`, `knobs.py`): Central cognitive loop, deterministic invariant rules, state transitions, and tunable knobs.
- **`attention/`** (`salience.py`, `situations.py`, `expectation_monitor.py`, `resolution.py`): Evaluates situational salience and tracks expected vs. observed outcomes.
- **`arbitration/`** (`escalation.py`, `timing.py`, `workspace.py`): Determines *how* and *when* to surface an insight (voice interrupt, HUD notice, or silent log).
- **`execution/`** (`action_gate.py`, `tier_router.py`, `self_check.py`, `why_reporter.py`, `digest.py`): Safety-gates actions, routes across execution tiers, and generates human-readable *why* explanations.
- **`learning/`** (`bandit.py`, `dual_ascent.py`, `shadow_mode.py`, `uplift_review.py`, `propensity_log.py`, `feedback_router.py`): Contextual bandit policy optimization paired with a two-way Lagrangian dual-ascent controller that prevents "silence collapse."
- **`memory/`** (`episodic.py`, `semantic.py`, `prospective.py`, `epistemic_graph.py`, `commitment_engine.py`, `commitment_classifier.py`, `hybrid_retrieval.py`, `embedder.py`, `tom.py`): Hybrid BM25/vector retrieval, prospective commitments, epistemic knowledge graph, and Theory-of-Mind modeling.
- **`sensory/` & `daemon/`** (`bus.py`, `hawkes.py`, `screen_diff.py`, `vad_worker.py`, `phone_bridge.py`, `win32_sensors.py`, `hardware_probes.py`, `app_profiler.py`): Diurnal-weekend Hawkes point-process absence detection, screen delta hashing, and Win32 hardware/window probes.
- **`security/`** (`egress_guard.py`, `pseudonymizer.py`, `provenance.py`, `action_gate.py`): Redacts PII, API keys, and sensitive tokens before outbound cloud calls.

### 6.3 Proactive Social & Environmental Awareness (`src/brain/awareness/proactive/`)
[`src/brain/awareness/proactive/`](src/brain/awareness/proactive) ensures I act with situational and social tact rather than behaving like a noisy cron job:
- **Core Coordinator & Policy** (`coordinator.py`, `emotion.py`, `reasoning.py`, `situation.py`, `social_policy.py`, `contracts.py`, `adapter.py`): Computes PAD emotional trajectories, circadian modulation, and interruption appropriateness.
- **Multi-Domain Signal Collectors**:
  - `communication/social_signals.py` — messaging cadence and social context
  - `environmental/world_signals.py` — weather and ambient world state
  - `temporal/rhythm_signals.py` — circadian and work-rhythm patterns
  - `sensory/presence_signals.py` & `user_mood.py` — operator presence and mood estimation
  - `system/runtime_signals.py` & `memory/cognitive_signals.py` — runtime health and memory triggers
  - `hooks/` (`cognitive_hooks.py`, `globe_weather_hooks.py`, `hardware_hooks.py`, `user_and_focus_hooks.py`)
- **Companion Delivery** (`delivery/companion_phrasing.py`): Shapes proactive speech/text into natural companion phrasing.

### 6.4 3D Robotic Avatar & Viseme Rig (`src/face/`)
[`src/face/`](src/face) renders my real-time 3D avatar (`model.glb`) inside [`face_renderer.html`](src/face/face_renderer.html) via Three.js (`vendor/three.min.js`, `GLTFLoader.js`, `OrbitControls.js`, `mouth_rig_57.js`) and [`face_server.py`](src/face/face_server.py) / [`face_widget.py`](src/face/face_widget.py). [`lypsyn/lipsync.py`](src/face/lypsyn/lipsync.py) and [`lypsyn/viseme.py`](src/face/lypsyn/viseme.py) fuse 24 kHz FFT spectral formants with phonetic text tokens using asymmetric exponential smoothing.

### 6.5 Desktop Studio & TypeScript WebGL Dashboard (`src/dashboard/`, `src/dashboard.ts/`)
[`src/dashboard/`](src/dashboard) and [`src/dashboard.ts/`](src/dashboard.ts) provide the PySide6 desktop shell (`main.py`, `window.py`, `cyber_titlebar.py`, `speech_worker.py`), integrated chat (`chat/`), `.launcher/` CLI bootstrapper (`bootstrap.py`, `doctor.py`, `wt_tabs.py`), and `.overseer/` crash recovery (`supervisor.py`, `crash_analyzer.py`, `webgl_sentinel.ts`).

### 6.6 Universal MCP Bridge & Tool Registry (`src/tools/`)
- **[`src/tools/mcp/`](src/tools/mcp)**: Stdio JSON-RPC 2.0 `MCPManager` (`mcp_manager.py`), `bridge/` (`universal_bridge.py`, `bridge_manager.py`, `gemini_converter.py`, `process_reaper.py` using Win32 Kernel Job Objects), `cached_declarations.json` for fast boot, and `code_sandbox.py` for isolated PowerShell/Python execution.
- **[`src/tools/registry/`](src/tools/registry)**: Central async `dispatcher.py`, `arg_validator.py`, `bg_process_registry.py`, `deferred_router.py`, `dev_tools.py`, `voice_tools.py`, `env_config_tool.py`, and `private/dronzer_tools.py`.

### 6.7 Multi-Provider LLM Gateway & Routers (`src/providers/`, `src/routers/`)
[`src/providers/`](src/providers) implements a resilient 14-provider catalog (`anthropic`, `cloudflare`, `cohere`, `deepseek`, `edenai`, `gemini`, `groq`, `mistral`, `ollama`, `openai`, `openrouter`, `perplexity`, `together`, `xai`) guarded by [`circuit_breaker.py`](src/providers/circuit_breaker.py) and [`health_monitor.py`](src/providers/health_monitor.py), orchestrated by [`src/routers/llm_router.py`](src/routers/llm_router.py) and [`prompt_caching.py`](src/routers/prompt_caching.py).

### 6.8 Message Gateway Core (`src/mgc/`)
[`src/mgc/`](src/mgc) is an autonomous inbound message gateway (`core.py`, `bandit.py`, `messages_db.py`, `runtime.py`, `server.py`, `ui.py`) featuring ASGI/HTTP/permission hooks (`hooks/`), PII/secret detectors (`scan/detectors.py`, `mgc_scanner.py`), and cognitive bridge adapters (`adapters/cognitive_adapter.py`).

### 6.9 Autonomous Agent Helpers & Core Orchestration (`src/helpers/`, `src/core/`)
- **[`src/helpers/agent/`](src/helpers/agent)**: `autonomous_runner.py`, `cycle_breaker.py` (cryptographic loop guard), `execution_ledger.py`, `fault_handler.py`, `output_sentinel.py`, `session_journal.py`, `subagent_spawner.py`, `token_window.py`, `transcript_hygiene.py`, `watchdog.py`.
- **[`src/core/`](src/core)**: `system.py`, `cognitive_bridge.py`, `daemon_manager.py`, `memory.py`, `situation.py`, `sqlite_safe.py` (WAL-safe SQLite wrapper).

### 6.10 Actions, Social Connections & Server (`src/actions/`, `src/connections/`, `src/server/`)
- **[`src/actions/`](src/actions)**: `globe.py`, `globe_satellites.py`, `map.py`, `study_guard.py`, `call_assistant.py`, `system/device_location.py`, `system/open_app.py`.
- **[`src/connections/instagram/`](src/connections/instagram)**: Browser-automated Instagram MCP service (`service.py`, `database.py`, `auth/`, `browser/`, `mcp/`).
- **[`src/server/`](src/server)**: Local REST API (`api/`) and Dronzer server (`dronzer/`).

---

## 7. Research Paper & Mathematical Foundations

All formal mathematical derivations—including PAD homeostatic decay, MAUA utility arbitration, the Diurnal-Weekend Hawkes + BH-FDR absence model, Two-Way Dual-Ascent threshold control ("No Silence Collapse"), EchoGuard orthogonal subspace projection, and formant/viseme blending—live in:

- **[`docs/AYU_COGNITIVE_PAPER.md`](docs/AYU_COGNITIVE_PAPER.md)**

---

## 8. Things My Dev Is Still Fixing (Roadmap & Known Quirks)

- [ ] **Dockerfile Entrypoint**: [`Dockerfile`](Dockerfile) currently references `scripts/live_mic_tester.py --headless`, which needs a dedicated headless mode or updated entrypoint (`run_mgc.py` / `run_cognitive_tui.py`).
- [ ] **CLI Packaging Entrypoint**: [`pyproject.toml`](pyproject.toml) lists `ayu = "src.ayu.cli:main"`, which is pending consolidation with `run_dash.py`.
- [ ] **Media Assets**: Capturing and embedding live GIFs/screenshots for the 3D Holo-Orb and Cognitive TUI.
- [ ] **Cross-Platform Support**: Windows 11 is primary; Linux/macOS audio and accessibility fallbacks are still in progress.

---

## 9. Quick Start, Configuration & Testing

1. **Clone the repository**
   ```powershell
   git clone https://github.com/AyuGod/<repo-name>.git
   cd <repo-name>
   ```
2. **Create a virtual environment & install dependencies**
   ```powershell
   uv sync
   # or: pip install -r requirements.txt
   ```
3. **Configure environment variables**
   ```powershell
   Copy-Item .env.example .env
   ```
   Populate your API keys (e.g., `GEMINI_API_KEY_MAIN`, `GEMINI_API_KEY`) in `.env`. Never commit `.env` or any secrets.
4. **Run A.Y.U.**
   ```powershell
   python run_dash.py
   # or inspect the Cognitive Engine TUI:
   python run_cognitive_tui.py
   ```
5. **Run Verification Checks**
   ```powershell
   ruff check src scripts tests
   pyright
   pytest
   ```

---

## 10. Contributing & License

- **Pull Requests Welcome**: Found a bug in my cognitive loop or want to sharpen my speech filters? Read [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) and submit a PR!
- **Strict License**: Governed by a strict proprietary source-available license ([`LICENSE.md`](LICENSE.md)). You may run the software unmodified for personal, non-commercial use and submit Pull Requests to this repository. Copying, modifying for standalone use, republishing, and redistribution are strictly prohibited.
