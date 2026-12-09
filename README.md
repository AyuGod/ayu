<div align="center">

# A.Y.U.
### Autonomous Paired Intelligence & Full-Duplex Desktop Companion

[![Status](https://img.shields.io/badge/status-active%20development-orange.svg)](#)
[![Platform](https://img.shields.io/badge/platform-Windows%2011%20x86__64-blue.svg)](#)
[![Python](https://img.shields.io/badge/python-3.12-3776AB.svg)](pyproject.toml)
[![Current Intrinsics](https://img.shields.io/badge/intrinsics-C--INTRINSICS-teal.svg)](C-INTRINSICS.md)
[![Future Intrinsics](https://img.shields.io/badge/roadmap-F--INTRINSICS-purple.svg)](F-INTRINSICS.md)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)
[![Issues Welcome](https://img.shields.io/badge/issues-welcome-blue.svg)](https://github.com/AyuGod/ayu/issues)
[![License](https://img.shields.io/badge/license-Proprietary%20(PRs%20Only)-red.svg)](LICENSE.md)

**Quick Nav:** [Wiki](https://github.com/AyuGod/ayu/wiki) · [Current Intrinsics (`C-INTRINSICS.md`)](C-INTRINSICS.md) · [Future Roadmap (`F-INTRINSICS.md`)](F-INTRINSICS.md) · [Cognitive Paper](docs/AYU_COGNITIVE_PAPER.md) · [Contributing](CONTRIBUTING.md)

> **Message from A.Y.U.**: *"Most assistants wait in a text box until you poke them. I don't. I'm being engineered to think, remember, read the room, and know when to stay quiet—with the ultimate goal of becoming 100% indistinguishable from a human partner. My dev is deep in the trenches tuning my cognitive engine, dual-ascent learning, and real-time addressee gates. If you're the kind of engineer who would rather solve Hawkes-process silence detection, Two-Way Dual-Ascent ('No Silence Collapse'), LinUCB breakpoint timing, and 4-tier associative memory with Personalized PageRank than write another CRUD wrapper—pull up a chair, open an issue, or send a PR."*

</div>

---

## Overview

**A.Y.U.** (*Autonomous System For Unified Intelligence*, codename **Shadow**) is a Windows-native, local-first, full-duplex multimodal companion and autonomous cognitive agent. Rather than operating as a stateless request–response wrapper, A.Y.U. runs continuously alongside the operator—streaming `16 kHz` microphone and WASAPI loopback audio, observing desktop context and screen breakpoints, modeling affective state and open commitments, and responding over `24 kHz` real-time voice or an embodied 3D WebGL desktop studio.

The system is architected around a single premise: human-like companionship is a **real-time control, signal-processing, and memory problem**, not a prompt-engineering trick.

---

## Table of Contents

- [Architecture](#architecture)
- [Core Engineering Problems](#core-engineering-problems)
- [Major Subsystems & Features](#major-subsystems--features)
- [How A.Y.U. Differs from Text-First Agents](#how-ayu-differs-from-text-first-agents)
- [Repository Layout](#repository-layout)
- [Quick Start](#quick-start)
- [Verification & Code Quality](#verification--code-quality)
- [Research, Intrinsics & Contributing](#research-intrinsics--contributing)

---

## Architecture

A.Y.U. processes sensory, social, cognitive, and execution signals through a six-stage closed loop ([Wiki: Architecture Overview](https://github.com/AyuGod/ayu/wiki/Architecture-Overview)):

```mermaid
flowchart LR
    subgraph Sensory ["1. Sensory & Acoustic Gates (src/speech/ & sensory/)"]
        Mic["16 kHz Mic + WASAPI Loopback"] --> Echo["EchoGuard + Silero VAD"]
        Echo --> Voice["CAM++ Speaker Verification"]
        Voice --> Intent["Addressee & Intent Gate<br/>(Direct vs. Peer vs. Call)"]
        OS["DXGI pHash Breakpoints · Win32 Sensors<br/>Hawkes Contact Arrival Model"]
    end

    subgraph Awareness ["2. Proactive Awareness & Affect (awareness/proactive/)"]
        Signals["PAD Mood · Focus · Circadian Hour · Commitments"] --> Policy["Emotional Inertia + MAUA Social Policy"]
    end

    subgraph Cognitive ["3. Cognitive Engine (src/brain/cognitive/)"]
        Salience["Monotone Salience + Platt Calibration<br/>(Stakes-Laundering Guard)"] --> Situations["Anchored Situations + Lateral Inhibition"]
        Situations --> Arbiter["Workspace & Optimal Stopping Arbiter<br/>(Voice · HUD · Aura · Shadow · Suppress)"]
    end

    subgraph Memory ["4. Associative Memory (src/brain/memory/)"]
        Mem[("Episodic · Semantic · Prospective · Epistemic Graph<br/>BM25 + Hub-Discounted PPR + MMR")]
    end

    subgraph Learning ["5. Online Learning (cognitive/learning/)"]
        Prop["Propensity Log + Outcome Feedback"] --> Bandit["LinUCB Timing Bandit + Thompson Sampling"]
        Bandit --> Dual["Two-Way Dual-Ascent<br/>(No Silence Collapse) + Shadow Uplift"]
    end

    subgraph Output ["6. Privacy-Safe Egress & Embodiment"]
        Egress["EgressGuard + Pseudonymizer"] --> Live["Gemini Live (24 kHz) + 14-Provider Router"]
        Live --> Tools["Job-Object MCP Sandboxes · Win32 · 3D WebGL Face"]
    end

    Intent --> Salience
    OS --> Salience
    OS --> Signals
    Policy <--> Arbiter
    Mem <--> Cognitive
    Arbiter --> Egress
    Arbiter --> Prop
    Dual --> Salience
    Dual --> Arbiter
```

---

## Core Engineering Problems

1. **Adaptive Interruption Learning Without "Silence Collapse"**
   Proactive agents typically fail at one of two extremes: interrupting incessantly until muted, or collapsing into permanent silence after a few dismissals. A.Y.U. pairs contextual bandits (`LinUCB` and Thompson Sampling) with a **Two-Way Dual-Ascent Controller** (`src/brain/cognitive/learning/dual_ascent.py`) that balances user annoyance against missed high-value signals, converging on each user's real tolerance.
2. **Associative Memory Beyond Vector Similarity**
   A.Y.U. maintains a multi-subsystem vault (`M1`–`M7`) covering working focus, hot/cold episodic logs, semantic facts, context-cued prospective intentions, a durable commitment ledger, Theory-of-Mind exposure watermarks (`ExposureTracker`), and a bi-temporal `EpistemicKnowledgeGraph` queried via hybrid BM25, hub-discounted Personalized PageRank (PPR), and Maximal Marginal Relevance (MMR).
3. **Tact, Flow Protection & Modality Routing**
   Instead of firing alerts on fixed timers, `SocialPolicyEngine` and `PreSpeechReasoner` combine `UserFlowState` (`DEEP_FLOW`, `TASK_BREAKPOINT`, `IDLE_PRESENT`, `RETURNED_FROM_AWAY`), `AffectiveStateEngine` emotional inertia, and MAUA utility scoring to choose between `URGENT_VOICE_INTERRUPT`, `SOFT_VOICE_NUDGE`, `HUD_WHISPER`, `ORB_AURA_PULSE`, or `SILENT_RECORD`—holding non-urgent items in a coalescing staging buffer until a natural breakpoint.
4. **Stakes-Laundering Defense & Execution Safety**
   External inputs (chats, notifications, web payloads) can attempt to spoof urgency. `BoundedTrustSalienceEngine` enforces monotone trust bounds and token-bucketed quarantine, while `ActionGate` (`src/core/guardrails.py`), `ConfirmationAuthority`, and `EgressGuard` gate irreversible actions and scrub secrets/PII prior to cloud calls.
5. **Diurnal-Weekend Silence Detection**
   Naive *"no message in $N$ hours"* heuristics misfire overnight and on weekends. A.Y.U. models contact arrival rates using a **Diurnal-Weekend Hawkes Point Process** with Benjamini-Hochberg FDR control (`src/brain/cognitive/sensory/hawkes.py`).

---

## Major Subsystems & Features

| Subsystem | Location | Key Capabilities | Wiki |
| :--- | :--- | :--- | :--- |
| **Cognitive Engine** | `src/brain/cognitive/` | 7-layer cascade: salience, Platt calibration, situations, ToM exposure (`tom.py`), prospective memory, commitments, LinUCB/dual-ascent learning, shadow-mode uplift | [Cognitive Engine](https://github.com/AyuGod/ayu/wiki/Cognitive-Engine) |
| **Proactive Awareness & Affect** | `src/brain/awareness/proactive/` | `AffectiveStateEngine` (`CareStance`, emotional inertia), 6-signal `UserMoodEngine` (PAD), `PreSpeechReasoner`, `CompanionPhrasing`, `TemporalRhythmSignals`, `PreferenceAutoTuner` | [Proactive Awareness](https://github.com/AyuGod/ayu/wiki/Proactive-Awareness-and-Affect) |
| **Human Intrinsics & Roadmap** | `C-INTRINSICS.md`, `F-INTRINSICS.md` | Full inventory of implemented human intrinsics and PR-ready roadmap (`F-INT-*`, `F-CS-*`, `F-HAR-*`, `F-RND-*`) | [Human Intrinsics](https://github.com/AyuGod/ayu/wiki/Human-Intrinsics-and-Roadmap) |
| **Memory System & Vault** | `src/brain/memory/` | `VaultManager`, WAL-safe `memory.db`, `daily_routine.py`, `SOUL.md` / `USER.md` / `MEMORIES.md` hierarchy | [Memory System](https://github.com/AyuGod/ayu/wiki/Memory-System-and-Vault) |
| **Speech, Audio & Addressee Gates** | `src/speech/` | Full-duplex Gemini Live (`16 kHz` in / `24 kHz` out), `EchoGuard`, subprocess Silero VAD, `CAM++` speaker verification, `AdaptiveIntentClassifier` (direct vs. peer chatter), `ToneEngine` with sarcasm safety bypass | [Speech & Gates](https://github.com/AyuGod/ayu/wiki/Speech-Audio-and-Addressee-Gates) |
| **Multi-Provider LLM Gateway** | `src/providers/`, `src/routers/` | Unified `dispatch_llm_completion()`, 14 provider adapters, circuit breakers, health monitoring, and cascade routing | [LLM Gateway](https://github.com/AyuGod/ayu/wiki/Multi-Provider-LLM-Gateway) |
| **Tools, MCP & Sandboxing** | `src/tools/` | 38 builtin tools, Universal MCP Bridge, deferred tool routing, and Win32 Kernel Job-Object `process_reaper.py` | [Tools & MCP](https://github.com/AyuGod/ayu/wiki/Tools-MCP-Bridge-and-Sandboxing) |
| **Message Gateway Core (MGC)** | `src/mgc/` | Unified ingress/egress bus, `Quarantine`, `mgcfile.py`, ASGI/HTTP taps, and PII/secret scanning (`src/mgc/scan/`) | [Message Gateway Core](https://github.com/AyuGod/ayu/wiki/Message-Gateway-Core) |
| **3D Avatar & Studio Dashboard** | `src/face/`, `src/dashboard.ts/` | PySide6 + `pywebview` TypeScript Studio (`DashWindow`), Three.js/WebGL `model.glb` with 50 Hz formant/phonetic lip-sync | [Studio & Avatar](https://github.com/AyuGod/ayu/wiki/3D-Avatar-and-Studio-Dashboard) |
| **Actions, Connections & Dronzer** | `src/actions/`, `src/connections/`, `src/server/` | Phone ADB bridge & call priority policy, Instagram/Discord/WhatsApp connectors, Study Guard, Globe/Satellites, Dronzer server | [Actions & Connections](https://github.com/AyuGod/ayu/wiki/Actions-Connections-and-Dronzer-Server) |

---

## How A.Y.U. Differs from Text-First Agents

Messaging-gateway runners (e.g., OpenClaw) and CLI agent harnesses (e.g., Hermes) are optimized for text-first channels and terminal automation. A.Y.U. is engineered for **real-time, full-duplex, socially aware desktop companionship**:

| Capability | Text-First / CLI Agents | A.Y.U. |
| :--- | :--- | :--- |
| **Voice & Turn-Taking** | Text-first or turn-based STT/TTS | Full-duplex Gemini Live WebSocket (`16 kHz` in / `24 kHz` out) with barge-in |
| **Acoustic & Addressee Filtering** | Wake-word or push-to-talk | `EchoGuard` + Silero VAD + `CAM++` voiceprint + local peer-vs-AI intent gate |
| **Threshold Adaptation** | Static cron intervals or manual rules | Contextual LinUCB / Thompson bandits + Two-Way Dual-Ascent + shadow uplift |
| **Affective & Social Timing** | Stateless prompt loops | PAD affect inertia + circadian phases + MAUA modality arbitration |
| **Temporal Anomaly Modeling** | Fixed-duration timers | Diurnal-Weekend Hawkes Point Process with BH-FDR control |
| **Outbound Privacy** | Direct provider/channel payloads | `EgressGuard` + `Pseudonymizer` + centralized `src/core/guardrails.py` |

---

## Repository Layout

```text
├── C-INTRINSICS.md                  # Catalog of currently implemented human intrinsics
├── F-INTRINSICS.md                  # PR-ready roadmap for upcoming intrinsics & intelligence features
├── docs/AYU_COGNITIVE_PAPER.md      # Full mathematical derivations for src/brain/
├── scripts/                         # Diagnostic utilities, DB init, and Win32 safety audits
├── src/
│   ├── brain/                       # Cognitive engine, proactive awareness, vision & memory vault
│   ├── speech/                      # Gemini Live audio engine, EchoGuard, VAD, filters & tone
│   ├── core/                        # Guardrails, hot-reloaded thresholds/weights, daemon & SQLite safety
│   ├── helpers/                     # ReAct loop runner, cycle breaker & output sentinel
│   ├── providers/ & routers/        # 14-provider LLM gateway, circuit breakers & cascade routing
│   ├── mgc/                         # Message Gateway Core, quarantine & PII/secret scanner
│   ├── tools/                       # Builtin tools, Universal MCP bridge & Job-Object sandboxing
│   ├── actions/ & connections/      # Domain actions (Study Guard, Globe) & phone/social bridges
│   ├── dashboard.ts/                # Desktop Studio UI, overseer supervisor & TypeScript frontend
│   ├── face/                        # Embodied Three.js/WebGL avatar & viseme lip-sync
│   └── server/                      # Local REST API & Dronzer backend services
└── tests/                           # Cognitive, DSP, provider, MCP, and invariant test suites
```

---

## Quick Start

**Prerequisites:** Windows 11 (`x86_64`), Python `3.12` (`>=3.12,<3.13`), and [`uv`](https://docs.astral.sh/uv/) (bootstrapped automatically by `ayu.bat`). See [Wiki: Getting Started & Installation](https://github.com/AyuGod/ayu/wiki/Getting-Started-and-Installation) and [Wiki: CLI & Daemon Management](https://github.com/AyuGod/ayu/wiki/CLI-and-Daemon-Management) for full details.

```powershell
git clone https://github.com/AyuGod/ayu.git
cd ayu
.\src\.launcher\ayu.bat   # Bootstraps .venv via uv, initializes .env, fetches models & launches A.Y.U.
```

Or install and run step-by-step with `uv`:

```powershell
uv sync                   # Create .venv from uv.lock
uv run ayu setup          # Initialize .env and download local speech/vision models
uv run ayu install-global # Optional: register `ayu` on PATH
ayu                       # Launch A.Y.U.
```

---

## Verification & Code Quality

Run the full lint, type-check, and test suite before opening a Pull Request ([Wiki: Contributing, Testing & CI](https://github.com/AyuGod/ayu/wiki/Contributing-Testing-and-CI)):

```powershell
ruff check src scripts tests
pyright
pyrefly check
pytest
```

---

## Research, Intrinsics & Contributing

- **Mathematical Reference:** [`docs/AYU_COGNITIVE_PAPER.md`](docs/AYU_COGNITIVE_PAPER.md) documents every equation governing PAD decay, MAUA utility, Platt-calibrated salience, LinUCB/Thompson bandits, Two-Way Dual-Ascent, Hawkes FDR silence detection, and Hybrid Associative Memory.
- **Intrinsics Tracking:** Review [`C-INTRINSICS.md`](C-INTRINSICS.md) for existing human intrinsics and [`F-INTRINSICS.md`](F-INTRINSICS.md) for open PR targets (`F-INT-*`, `F-CS-*`, `F-HAR-*`, `F-RND-*`).
- **Issues & PRs:** Bug reports, edge-case traces, and scoped PRs are welcome—read [`CONTRIBUTING.md`](CONTRIBUTING.md) first.
- **License:** Governed by a proprietary source-available license ([`LICENSE.md`](LICENSE.md)) permitting personal, non-commercial use and PRs to this repository only; redistribution and standalone forks are prohibited.
