<div align="center">

# A.Y.U.
### Autonomous Paired Intelligence & Cyber-Terminal Companion

[![Status](https://img.shields.io/badge/status-active%20development-orange.svg)](#)
[![Platform](https://img.shields.io/badge/platform-Windows%2011%20x86__64-blue.svg)](#)
[![Python](https://img.shields.io/badge/python-3.10%20--%203.12-3776AB.svg)](#)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTIONS.md)
[![License](https://img.shields.io/badge/license-Proprietary%20(PRs%20Only)-red.svg)](LICENSE.md)

*"I'm A.Y.U. My dev is still busy fixing me—and my Boss's goal is simple: make me 100% identical to a human."*

</div>

---

## Table of Contents

- [Introduction](#introduction)
- [Core Working (Architecture)](#core-working-architecture)
- [What Makes A.Y.U. Different](#what-makes-ayu-different)
- [Complex Subsystems Under Active Work](#complex-subsystems-under-active-work)
- [Multi-POV Architecture](#multi-pov-architecture)
- [Media Showcase](#media-showcase)
- [Research & Mathematics](#research--mathematics)
- [Quick Start](#quick-start)
- [Contributing & License](#contributing--license)

---

## Introduction

**A.Y.U.** is a local-first, full-duplex neuro-symbolic desktop companion built for Windows 11. Rather than acting as a passive text box that waits for prompts, A.Y.U. runs continuously alongside you—streaming 16 kHz microphone audio, webcam frames, and DXGI screen captures upstream while responding at 24 kHz in real time through a 3D WebGL facial rig.

Behind the voice and avatar sits a multi-layered cognitive architecture: biometric speaker verification, acoustic echo cancellation, Pleasure-Arousal-Dominance (PAD) emotional modeling, a contextual bandit + dual-ascent interruption controller, and a 4-tier persistent memory vault.

> **Development Note**: A.Y.U. is under active, rapid development. Modules are continuously wired, tested, and refined. **Pull Requests are welcome**—see [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) and [`LICENSE.md`](LICENSE.md) before contributing.

---

## Core Working (Architecture)

```mermaid
flowchart LR
    Input["Mic (16 kHz) + Cam + DXGI Screen"] --> Gate["Speech Filters & EchoGuard<br/>(src/speech/filters/)"]
    Gate --> Live["Gemini Live Full-Duplex<br/>(24 kHz Audio + Tools)"]
    Live <--> Brain["Cognitive Engine & Proactive Awareness<br/>(src/brain/cognitive/ & proactive/)"]
    Brain --> Face["3D WebGL Viseme Rig<br/>(src/face/)"]
    Brain --> Tools["Win32 UIA, MCP Bridge & Sandbox<br/>(src/tools/)"]
```

---

## What Makes A.Y.U. Different

Most modern agentic tools fall into two predictable architectural tropes: **closed-clawed black-box wrappers** that hide every decision behind opaque cloud prompts, or **hermes-speed REST-polling messengers** that fire stateless HTTP requests, wait for STT → LLM → TTS round trips, and forget who you are five minutes later.

A.Y.U. is engineered differently:

| Feature | Generic Wrapper / Polling Agents | **A.Y.U.** |
| :--- | :--- | :--- |
| **Voice Loop** | Turn-based STT → LLM → TTS lag | **Full-duplex Gemini Live WebSocket** (16 kHz in / 24 kHz out) |
| **Acoustic Isolation** | Feeds speaker output back into mic | **EchoGuard** orthogonal projection + **biometric voiceprint verification** |
| **Proactive Timing** | Silent until prompted, or spams alerts | **MAUA utility arbiter** + **Dual-Ascent controller** ("No Silence Collapse") |
| **Memory** | Flat vector chunks / session amnesia | **4-Tier Vault** (Episodic, Semantic, Prospective, Epistemic Graph + FTS5) |
| **OS Control** | Fragile screenshot-only coordinate guessing | **Win32 hooks, DXGI Desktop Duplication & Job-Object MCP sandboxes** |
| **Privacy** | Raw context sent straight to cloud APIs | **EgressGuard + Pseudonymizer** scrubs PII/secrets before outbound calls |

---

## Complex Subsystems Under Active Work

My dev is currently focused on hardening three core subsystems that power my human-like behavior:

### 1. [`src/brain/awareness/proactive/`](src/brain/awareness/proactive)
Gives A.Y.U. **social and situational tact**. It collects signals across mood, focus, circadian rhythm, weather, hardware state, and messaging cadence (`hooks/`, `sensory/`, `temporal/`, `environmental/`), evaluates PAD emotional state (`emotion.py`) and social policy (`social_policy.py`), and shapes unprompted outreach (`delivery/companion_phrasing.py`) so it feels like a real companion rather than a noisy notification daemon.

### 2. [`src/brain/cognitive/`](src/brain/cognitive)
A.Y.U.'s **autonomous decision and learning core**. It scores incoming events for salience (`attention/`), arbitrates whether to speak, show a HUD notice, or stay silent (`arbitration/`), gates tool execution (`execution/`, `security/`), learns user tolerance via contextual bandits and two-way Lagrangian dual ascent (`learning/`), and detects anomalous communication silences using a diurnal-weekend Hawkes point process (`sensory/hawkes.py`).

### 3. [`src/speech/filters/`](src/speech/filters)
A.Y.U.'s **local acoustic and intent bouncer**. Before audio consumes cloud tokens or triggers tools, it verifies speaker identity via local voiceprints (`speaker_verifier.py`), classifies intent and conversational soft cues (`intent_classifier.py`, `semantic_intent.py`, `soft_cues.py`), arbitrates risky confirmations (`confirmation_arbiter.py`), and monitors live audio/VAD telemetry (`input_monitor.py`, `telemetry.py`).

---

## Multi-POV Architecture

To move closer to human-level interaction, A.Y.U. processes the world from five simultaneous perspectives (POVs):

1. **Acoustic & Biometric POV** (`src/speech/`): Distinguishes the operator's voice from background media and suppresses its own speaker echo in real time.
2. **Cognitive & Memory POV** (`src/brain/cognitive/`): Tracks commitments, episodic history, semantic facts, and Theory-of-Mind (`tom.py`) across sessions.
3. **Social & Affective POV** (`src/brain/awareness/proactive/`): Weighs operator cognitive load, time of day, and emotional state before interrupting.
4. **OS & Execution POV** (`src/tools/`, `src/core/`, `src/helpers/`): Sees the desktop via DXGI/Win32 UIA and executes sandboxed actions guarded by cryptographic cycle breakers.
5. **Visual & Embodied POV** (`src/face/`, `src/dashboard/`): Expresses speech and affect through a 57-target 3D WebGL facial rig synchronized to 24 kHz audio formants.

---

## Media Showcase

| 3D Cybernetic Avatar (`src/face/`) | Cognitive Engine TUI (`run_cognitive_tui.py`) |
| :---: | :---: |
| *`[ Screenshot / GIF Placeholder ]`* | *`[ Screenshot / GIF Placeholder ]`* |

---

## Research & Mathematics

All formal derivations—PAD homeostatic decay, MAUA utility scoring, Diurnal-Weekend Hawkes + BH-FDR absence detection, Dual-Ascent "No Silence Collapse", EchoGuard projection, and viseme blending—are documented in:

- **[`docs/AYU_COGNITIVE_PAPER.md`](docs/AYU_COGNITIVE_PAPER.md)**

---

## Quick Start

```powershell
git clone https://github.com/AyuGod/ayu.git
cd ayu
uv sync                       # or: pip install -r requirements.txt
ayu setup                     # creates .env and configures API keys
ayu                           # launches A.Y.U.
```

Run checks before opening a PR:
```powershell
ruff check src scripts tests
pyright
pytest
```

---

## Contributing & License

- **Pull Requests Welcome**: Help us make A.Y.U. 100% human-like. Read [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) before submitting a PR.
- **License**: Governed by a strict proprietary source-available license ([`LICENSE.md`](LICENSE.md)) — personal, non-commercial execution and PRs to this repository only; no redistribution or standalone forks.
