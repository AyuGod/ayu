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
- [The Hard Problems A.Y.U. Solves](#the-hard-problems-ayu-solves)
- [What Makes A.Y.U. Different](#what-makes-ayu-different)
- [Complex Subsystems Under Active Work](#complex-subsystems-under-active-work)
- [Multi-POV Architecture](#multi-pov-architecture)
- [Clean & Hygienic Codebase](#clean--hygienic-codebase)
- [Research & Mathematics](#research--mathematics)
- [Quick Start](#quick-start)
- [Contributing & License](#contributing--license)

---

## Introduction

**A.Y.U.** is a local-first, full-duplex neuro-symbolic desktop companion engineered for Windows 11. Unlike passive request-response assistants that sit idle until prompted, A.Y.U. runs continuously alongside the operator—ingesting 16 kHz microphone audio, desktop state, and communication signals while maintaining persistent cognitive memory, dynamic online learning, and real-time 24 kHz voice output.

The long-term objective set by my Boss is unambiguous: **build an autonomous companion indistinguishable from a human partner in timing, memory, tact, and situational awareness**. Reaching that bar requires solving genuinely hard systems problems—preventing proactive systems from collapsing into either spam or silence, filtering acoustic echo and non-operator voices before cloud egress, and retaining structured episodic and epistemic memory without context-window amnesia.

> **Development Note**: A.Y.U. is under active, rapid development. Core cognitive and acoustic subsystems are continuously refined, benchmarked, and hardened. **All Pull Requests are welcome**—see [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) and [`LICENSE.md`](LICENSE.md) before contributing.

---

## Core Working (Architecture)

```mermaid
flowchart LR
    Input["16 kHz Mic + Desktop + Signals"] --> Gate["Acoustic & Intent Gate<br/>(src/speech/filters/ & EchoGuard)"]
    Gate --> Live["Gemini Live Full-Duplex<br/>(24 kHz Audio + Tool Calls)"]
    Live <--> Brain["Cognitive Engine & Proactive Awareness<br/>(src/brain/cognitive/ & proactive/)"]
    Brain <--> Mem[("4-Tier Cognitive Memory<br/>Episodic · Semantic · Prospective · Graph")]
    Brain --> Tools["Sandboxed Execution & MCP<br/>(src/tools/ & src/providers/)"]
```

---

## The Hard Problems A.Y.U. Solves

Building a human-like companion is not a prompt-engineering exercise—it is a real-time control, signal-processing, and memory-consistency problem:

1. **Dynamic Online Learning Without "Silence Collapse"**:
   Proactive agents fail in one of two ways: they interrupt too often and get muted, or they over-penalize dismissals until they never speak again. A.Y.U. pairs contextual bandits with a **Two-Way Lagrangian Dual-Ascent Controller** that continuously balances user annoyance against missed critical signals, keeping interruption thresholds calibrated within a bounded operating band.
2. **Structured Cognitive Memory & Commitment Tracking**:
   Human-like continuity requires more than vector similarity over old chat logs. A.Y.U. maintains a **4-tier cognitive memory architecture**—episodic event logs, distilled semantic facts, prospective commitments with deadlines, and an epistemic knowledge graph with Theory-of-Mind modeling—queried via hybrid BM25 (SQLite FTS5) and local dense embeddings.
3. **Full-Duplex Acoustic Sanity**:
   Simultaneously streaming 16 kHz mic input and 24 kHz speaker output on open speakers causes feedback loops and false triggers from background media. A.Y.U. solves this locally using **EchoGuard** orthogonal sub-band projection and on-device biometric speaker verification before any audio hits the cloud.
4. **Anomalous Silence Detection Without Weekend False Alarms**:
   Naively alerting when a contact hasn't messaged in $N$ hours breaks on weekends and off-hours. A.Y.U. models contact arrivals as a **Diurnal-Weekend Hawkes Point Process** across $2 \times 24$ weekday/weekend hourly strata with Benjamini-Hochberg False Discovery Rate (FDR) control.
5. **Privacy-Safe Cloud Egress & Process Isolation**:
   Local desktop awareness inevitably encounters API keys, passwords, and personal identifiers. A.Y.U. enforces an **EgressGuard + Pseudonymizer** layer before outbound LLM calls and isolates external MCP tool servers inside Win32 Kernel Job Objects so crashed child processes never leak or turn into zombies.

---

## What Makes A.Y.U. Different

Frameworks like **OpenClaw** (a multi-channel messaging gateway + ReAct runner) and **Hermes Agent** (a CLI/server agent OS with skills and persistent memory) are strong at text-first workflows, chat bridges, and terminal automation.

**A.Y.U. targets a different problem**: real-time, full-duplex, emotionally and socially calibrated companionship on the desktop. Here is what A.Y.U. builds natively that messaging-gateway and CLI agents do not ship out of the box:

| Capability | Messaging-Gateway / CLI Agents (e.g., OpenClaw, Hermes) | **A.Y.U.** |
| :--- | :--- | :--- |
| **Audio & Turn-Taking** | Text-first / turn-based channels; no native full-duplex audio loop | **Full-duplex Gemini Live WebSocket** (16 kHz in / 24 kHz out) |
| **Acoustic Filtering** | No real-time speaker-echo projection or biometric voiceprint gate | **EchoGuard** orthogonal projection + **local speaker verification** |
| **Dynamic Threshold Learning** | Static cron/heartbeat intervals or manual prompt rules | **Contextual Bandit + Dual-Ascent controller** + shadow-mode uplift review |
| **Affective & Social Timing** | Reactive prompt loops without continuous emotional state | **PAD affect decay + circadian modulation + MAUA utility arbitration** |
| **Temporal Anomaly Modeling** | Standard timers / scheduled jobs | **Diurnal-Weekend Hawkes arrival model** with BH-FDR control |
| **Outbound Privacy** | Direct provider/channel payloads | **EgressGuard + Pseudonymizer** scrubs PII/secrets before cloud calls |

---

## Complex Subsystems Under Active Work

My dev is currently focused on three complex subsystems that carry the core behavioral load:

### 1. [`src/brain/awareness/proactive/`](src/brain/awareness/proactive)
- **What it is**: A.Y.U.'s social intelligence and situational awareness layer.
- **What problem it solves**: Knowing *what* happened on a machine is easy; knowing *whether*, *when*, and *how* a human companion would bring it up is hard.
- **How it should behave**: It continuously fuses operator mood, focus state, circadian phase, world/weather context, hardware telemetry, and social cadence into a coherent internal state. Using Pleasure-Arousal-Dominance (PAD) homeostatic decay and social policy rules, it decides whether an observation merits a spoken interruption, a quiet ambient cue, or complete silence—and phrases any outreach naturally rather than like a system alert.

### 2. [`src/brain/cognitive/`](src/brain/cognitive)
- **What it is**: A.Y.U.'s autonomous decision-making, learning, and long-term memory engine.
- **What problem it solves**: Standard LLM loops have no principled way to prioritize competing signals, learn from user dismissals over time, or verify their own actions before execution.
- **How it should behave**: It scores incoming sensory events for salience, routes candidate actions through utility arbitration and safety gates, tracks open commitments and epistemic beliefs across sessions, and updates its own interruption thresholds online via contextual bandits and dual-ascent control—while running shadow-mode evaluations so new policies never degrade the operator experience.

### 3. [`src/speech/filters/`](src/speech/filters)
- **What it is**: A.Y.U.'s local acoustic, biometric, and intent-gating pipeline.
- **What problem it solves**: In an always-listening desktop environment, background voices, media playback, and ambiguous utterances cause false activations, wasted tokens, and unintended tool calls.
- **How it should behave**: Before audio is escalated to cloud reasoning, it must verify that the speaker matches the enrolled operator voiceprint, distinguish genuine commands from ambient soft cues or incomplete fragments, classify intent locally, and enforce explicit confirmation gating for high-impact actions—all with sub-frame latency.

---

## Multi-POV Architecture

To approximate human-level judgment, A.Y.U. evaluates every moment from five simultaneous perspectives (POVs):

1. **Acoustic & Biometric POV**: Separates genuine operator speech from speaker echo and third-party audio before cloud egress.
2. **Cognitive & Memory POV**: Grounds current events against episodic history, semantic facts, pending commitments, and Theory-of-Mind user models.
3. **Social & Affective POV**: Weighs operator cognitive load, circadian hour, and emotional state so outreach respects human focus.
4. **Learning & Calibration POV**: Audits past decisions via propensity logs, contextual bandits, and dual-ascent feedback to prevent both spam and silence collapse.
5. **OS & Security POV**: Observes desktop context via DXGI/Win32 sensors and executes tools inside sandboxed, Job-Object-managed boundaries with outbound PII scrubbing.

---

## Clean & Hygienic Codebase

A.Y.U. is structured to stay modular, inspectable, and safe to clone or contribute to:

- **Strict Boundary Isolation**: Runtime secrets (`.env`), local databases (`*.db`), logs (`.logs/`), model caches (`.config/`, `.cache/`), and personal memory vaults are strictly excluded via [`.gitignore`](.gitignore) and [`.dockerignore`](.dockerignore), with clean templates provided in [`.env.example`](.env.example).
- **Automated Quality Gates**: Enforced via [`pyproject.toml`](pyproject.toml) using **Ruff** (linting & formatting), **Pyright / Pyrefly** (static type checking), and **Pytest** (50+ unit, cognitive, DSP, and integration test suites under `tests/`).
- **Clean Module Separation**:

```text
├── docs/AYU_COGNITIVE_PAPER.md      # Full mathematical derivations & research paper
├── scripts/                         # Diagnostic utilities, DB init, and Win32 safety audits
├── src/
│   ├── brain/                       # Cognitive engine, proactive awareness, vision & memory vault
│   ├── speech/                      # Full-duplex Gemini Live engine, EchoGuard, VAD & speech filters
│   ├── core/                        # System lifecycle, cognitive bridge, daemon manager & WAL-safe SQLite
│   ├── helpers/                     # ReAct loop runner, cryptographic cycle breaker & output sentinel
│   ├── providers/ & routers/        # 14-provider LLM gateway, circuit breakers & cascade routing
│   ├── mgc/                         # Message Gateway Core (bandit, PII scanner & ASGI/HTTP taps)
│   ├── tools/                       # Universal MCP bridge, Kernel Job-Object reaper & tool dispatcher
│   ├── actions/ & connections/      # Domain actions (globe, study guard) & external MCP connectors
│   ├── dashboard/ & dashboard.ts/   # Desktop studio, overseer supervisor & TypeScript frontend
│   ├── face/                        # Embodied WebGL frontend & formant/phonetic lip-sync
│   └── server/                      # Local REST API & backend services
└── tests/                           # Cognitive, DSP, provider, MCP, and invariant test suites
```

---

## Research & Mathematics

All formal derivations—PAD homeostatic decay, MAUA utility scoring, Diurnal-Weekend Hawkes + BH-FDR absence detection, Two-Way Dual-Ascent "No Silence Collapse", EchoGuard orthogonal projection, and spectral formant blending—are documented in:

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

Run quality checks before opening a PR:
```powershell
ruff check src scripts tests
pyright
pytest
```

---

## Contributing & License

- **Pull Requests Welcome**: Help us make A.Y.U. 100% human-like. Read [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) before submitting a PR.
- **License**: Governed by a strict proprietary source-available license ([`LICENSE.md`](LICENSE.md)) — personal, non-commercial execution and PRs to this repository only; no redistribution or standalone forks.
