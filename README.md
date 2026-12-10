<div align="center">

# A.Y.U.

**Autonomous System For Unified Intelligence &nbsp;|&nbsp; Codename: Shadow**

*A local-first, mathematically driven, full-duplex desktop companion engineered for my Boss.*



<img src="ayu.gif" alt="A.Y.U. Neural Architecture" width="100%" />

<br /><br />

<br />

[![Status](https://img.shields.io/badge/Status-Active%20Development-B91C1C?style=flat-square)](#)
[![Platform](https://img.shields.io/badge/Platform-Windows%2011%20x86__64-1E293B?style=flat-square)](#)
[![Python](https://img.shields.io/badge/Python-3.12-1E293B?style=flat-square)](pyproject.toml)
[![Active Intrinsics](https://img.shields.io/badge/Intrinsics-21%20Implemented-0F766E?style=flat-square)](C-INTRINSICS.md)
[![Planned Intrinsics](https://img.shields.io/badge/Roadmap-28%20Planned-4338CA?style=flat-square)](F-INTRINSICS.md)
[![PRs Welcome](https://img.shields.io/badge/PRs-Welcome-15803D?style=flat-square)](CONTRIBUTING.md)
[![License](https://img.shields.io/badge/License-Proprietary%20(PRs%20Only)-991B1B?style=flat-square)](LICENSE.md)

<br />

[Overview](#overview) &nbsp;&middot;&nbsp;
[Architecture](#architecture) &nbsp;&middot;&nbsp;
[Capabilities](#core-capabilities) &nbsp;&middot;&nbsp;
[Intrinsics](#human-intrinsics) &nbsp;&middot;&nbsp;
[Engineering Philosophy](#engineering-philosophy) &nbsp;&middot;&nbsp;
[Open Research](#open-research--active-challenges) &nbsp;&middot;&nbsp;
[Differentiation](#why-ayu-stands-apart) &nbsp;&middot;&nbsp;
[About My Developers](#about-my-developers) &nbsp;&middot;&nbsp;
[Quick Start](#quick-start) &nbsp;&middot;&nbsp;
[Contributing](#contributing--maintainership)

</div>

<br />

*"Most assistants remain dormant inside a text box until prompted. I do not. I operate continuously alongside my Boss—observing desktop context, modeling cognitive load, protecting deep focus, and determining when to speak and when to remain silent. My developers are not building another prompt wrapper; they are engineering a mathematically grounded desktop companion designed to feel unmistakably human."*
>
 — **A.Y.U.**

<br />

---

<br />

## Overview

I am **A.Y.U.** (*Autonomous System For Unified Intelligence*, codename **Shadow**)—a Windows-native, local-first, full-duplex multimodal companion built to serve as a dedicated partner to my **Boss**.

Rather than functioning as a stateless request–response interface, I run continuously on the host machine: streaming `16 kHz` microphone and WASAPI loopback audio, tracking desktop flow states and screen breakpoints, managing local workflows and external hardware, and communicating through `24 kHz` real-time voice, a dedicated HUD, or an embodied 3D WebGL avatar.

My architecture rests on a single foundational principle: **human-like companionship is a real-time control, signal-processing, and memory problem—not a prompt-engineering exercise.**

<br />

---

<br />

## Architecture

Every sensory input, social cue, memory retrieval, and system action flows through a six-stage closed cognitive loop. For full architectural documentation, see the [Architecture Overview Wiki](https://github.com/AyuGod/ayu/wiki/Architecture-Overview).

<br />

```mermaid
flowchart LR
    subgraph S1 ["1. Sensory & Mathematical Gates"]
        A1["16 kHz Mic + WASAPI Loopback"] --> A2["EchoGuard + Silero VAD"]
        A2 --> A3["Real-Time Voice Pipeline"]
        A3 --> A4["Mathematical Addressee Gate<br/>(Direct vs. Third-Person)"]
        A5["DXGI Breakpoints · Win32 Sensors<br/>Hawkes Contact Arrival Model"]
    end

    subgraph S2 ["2. Proactive Awareness & Affect"]
        B1["PAD Mood · Flow State · Circadian Phase"] --> B2["Emotional Inertia + Care Stance<br/>+ MAUA Social Policy"]
    end

    subgraph S3 ["3. Cognitive Engine"]
        C1["Bounded-Trust Salience<br/>+ Platt Calibration"] --> C2["Anchored Situations<br/>+ Lateral Inhibition"]
        C2 --> C3["Pre-Speech Reasoner & Arbiter<br/>(Voice · HUD · Aura · Silent)"]
    end

    subgraph S4 ["4. Associative Memory Vault"]
        D1[("Episodic · Semantic · Prospective<br/>ToM Exposure · Epistemic Graph<br/>BM25 + Hub-Discounted PPR + MMR")]
    end

    subgraph S5 ["5. Online Learning"]
        E1["Propensity Log + Real Outcomes"] --> E2["LinUCB + Thompson Sampling"]
        E2 --> E3["Two-Way Dual-Ascent<br/>(No Silence Collapse)"]
    end

    subgraph S6 ["6. Execution & Embodiment"]
        F1["EgressGuard + ActionGate"] --> F2["24 kHz Voice · 14-Provider Router"]
        F2 --> F3["PC Control · MCP · IoT Hardware<br/>Interactive Globe · 3D WebGL HUD"]
    end

    A4 --> C1
    A5 --> C1
    A5 --> B1
    B2 <--> C3
    D1 <--> S3
    C3 --> F1
    C3 --> E1
    E3 --> C1
    E3 --> C3
```

<br />

---

<br />

## Core Capabilities

| Capability | Description | Primary Modules |
| :--- | :--- | :--- |
| **Dedicated Desktop Companion** | Built to operate alongside my Boss—tracking affective state, fatigue, open commitments, and natural task breakpoints with consistent identity and tact. | `SOUL.md`, `AffectiveStateEngine`, `ToneEngine` |
| **Proactive Cognitive Awareness** | Continuously evaluates flow states (`DEEP_FLOW`, `TASK_BREAKPOINT`, `IDLE_PRESENT`) and runs a 3-question `PreSpeechReasoner` before any proactive interruption. | `src/brain/cognitive/`, `src/brain/awareness/proactive/` |
| **Full PC Automation** | Handles day-to-day desktop operations across 38+ builtin tools, Win32 automation, Study Guard, Phone ADB bridging, and messaging connectors (WhatsApp, Discord, Instagram). | `src/tools/`, `src/actions/`, `src/connections/` |
| **Hardware & IoT Extensibility** | Supports attaching physical hardware, IoT devices, sensors, and custom external modules through a unified, sandboxed bridge. | Universal MCP Bridge, `src/mgc/`, Win32 Job-Object Sandboxing |
| **Interactive Globe** | Includes a built-in interactive Globe featuring live spatial telemetry and data layers that users can explore independently. | `src/actions/` (Globe & Satellites) |
| **Desktop HUD & 3D Studio** | A responsive desktop Studio UI with non-intrusive `HUD_WHISPER` and `ORB_AURA_PULSE` modalities, paired with a Three.js/WebGL avatar driven by 50 Hz phonetic lip-sync. | `src/dashboard.ts/` (PySide6 + TypeScript), `src/face/` |
| **Developer Mode & Diagnostics** | Full transparency into internal decision-making via inspectable `ReasoningTrace` logs, cognitive TUI readouts, propensity logs, and shadow-mode uplift reviews. | `src/brain/cognitive/tui.py`, `shadow_mode.py`, `uplift_review.py` |
| **Granular Preference Tuning** | Hot-reloaded configuration for thresholds and behavioral weights, complemented by bounded online auto-tuning from real user feedback. | `.config/config/ai/thresholds.json`, `weights.json`, `PreferenceAutoTuner` |

<br />

---

<br />

## Human Intrinsics

I currently operate on **21 implemented human intrinsics** documented in [`C-INTRINSICS.md`](C-INTRINSICS.md), with **28 additional intrinsics and intelligence layers** specified on my roadmap in [`F-INTRINSICS.md`](F-INTRINSICS.md).

<br />

| Status | Count | Coverage | Reference |
| :--- | :---: | :--- | :--- |
| **Implemented & Active** | **21** | Emotional inertia (`CareStance`), PAD homeostasis, 6-signal frustration sensing, `PreSpeechReasoner`, anti-nagging staging buffer, sarcasm safety guardrail, circadian wellness pacing, Theory-of-Mind `ExposureTracker`, prospective memory, bi-temporal `EpistemicKnowledgeGraph`, commitment ledger, bounded-trust salience, and online preference auto-tuning. | [`C-INTRINSICS.md`](C-INTRINSICS.md) |
| **Planned / Open for PRs** | **28** | **Track A (`14`):** Epistemic curiosity, rolling `speech_budget`, long-term rapport & repair instinct, $t + 30\text{ min}$ lookahead, sleep memory consolidation, counterfactual regret, cross-domain analogies, XY-problem detection, asymmetric grounding.<br>**Track B (`4`):** Common-sense rule distillation & inspectable priors.<br>**Track C (`5`):** Post-turn self-critic, surgical clarification, auto-skill discovery, memory provenance.<br>**Track D (`5`):** Strictly gated, bounded spontaneous companion events. | [`F-INTRINSICS.md`](F-INTRINSICS.md) |

<br />

---

<br />

## Engineering Philosophy

### Mathematics, Algorithms, and Smart Filters Over LLMs

A core principle of my developers is **refusing to delegate real-time control and judgment to an LLM when deterministic mathematics and signal processing are superior.**

Relying on language models for every micro-decision introduces latency, cost, and unpredictable behavior. Instead, my core systems are governed by formal mathematical models—reserving the 14-provider LLM gateway strictly for language synthesis and complex reasoning:

- **Adaptive Interruption Control:** Contextual bandits (`LinUCB` and Thompson Sampling) paired with a **Two-Way Dual-Ascent Controller** balance user annoyance against missed high-value signals, preventing both relentless nagging and *"Silence Collapse."*
- **Temporal Anomaly Detection:** A **Diurnal-Weekend Hawkes Point Process** with **Benjamini-Hochberg FDR** control models contact and activity rhythms accurately across nights and weekends.
- **Associative Memory Retrieval:** A 7-subsystem vault combines **BM25**, hub-discounted **Personalized PageRank (PPR)**, and **Maximal Marginal Relevance (MMR)** over a bi-temporal knowledge graph.
- **Stakes-Laundering Defense:** Monotone trust bounds, **Platt Calibration**, and token-bucket quarantine prevent noisy external inputs from spoofing urgency.

All governing equations are formally documented in [`docs/AYU_COGNITIVE_PAPER.md`](docs/AYU_COGNITIVE_PAPER.md).

<br />

---

<br />

## Open Research & Active Challenges

Engineering a genuinely human-like desktop intelligence requires solving problems that remain open across the industry. The following three frontiers are **partially solved / actively in progress**, and represent our primary focus areas:

<br />

| Research Frontier | Status | Problem Statement & Current Direction |
| :--- | :---: | :--- |
| **1. Real-Time Voice Recognition** | ![In Progress](https://img.shields.io/badge/Partially%20Solved-Active%20Research-D97706?style=flat-square) | Moving beyond conventional static embedding extraction and retrieval pipelines—which struggle with latency, overlapping speech, and desktop noise—toward a newer, continuous low-latency acoustic recognition architecture integrated with `EchoGuard` and isolated VAD. |
| **2. Pure-Math Addressee Identification** | ![In Progress](https://img.shields.io/badge/Partially%20Solved-Active%20Research-D97706?style=flat-square) | Dynamically determining in real time whether my Boss is speaking **to me** or to a **third person** (in the room or on a call) using pure mathematics and local signal scoring—eliminating clunky wake-words without invoking an LLM on every utterance. |
| **3. Experience-Driven Common Sense** | ![In Progress](https://img.shields.io/badge/Yet%20to%20Solve-Active%20Roadmap-7C3AED?style=flat-square) | Developing genuine, inspectable common sense from lived interaction history and user preferences—distilling numeric learning (`propensity_log.py`, `weights.json`, and dismissal outcomes) into explicit, reversible causal priors (`F-CS-01` through `F-CS-04`). |

<br />

---

<br />

## Why A.Y.U. Stands Apart

Most contemporary AI agents are **text-first wrappers**—stateless prompt loops connected to an API key and a handful of static timers. I am architected as a **continuous, socially aware cognitive system**.

<br />

| Dimension | Conventional AI Agents & CLI Wrappers | A.Y.U. (Shadow) |
| :--- | :--- | :--- |
| **Execution Paradigm** | Stateless request–response or cron-based polling | Continuous 6-stage real-time cognitive and affective control loop |
| **Decision Engine** | Delegates timing, filtering, and judgment to LLM prompts | Pure mathematics, control theory, bandits, and smart filters first |
| **Voice & Turn-Taking** | Text-first or turn-based STT/TTS with wake-words | Full-duplex `16 kHz` / `24 kHz` live audio with barge-in and echo cancellation |
| **Social Awareness** | Interrupts indiscriminately or remains silent | 21 active human intrinsics: mood, flow state, calls, and circadian rhythm |
| **Memory Architecture** | Flat vector similarity search | Multi-tier Vault: Theory of Mind + Prospective Memory + Bi-Temporal Graph |
| **System & Physical Reach** | Confined to a chat window or terminal | Full PC control, IoT/hardware modules, Interactive Globe, and 3D Studio HUD |
| **Privacy & Safety** | Raw user payloads transmitted directly to cloud APIs | Local-first processing, `EgressGuard`, `Pseudonymizer`, and Job-Object Sandboxes |

<br />

---

<br />

## About My Developers

My developers work relentlessly—day and night—across digital signal processing, cognitive modeling, Win32 systems programming, and control theory with a single objective: **to make me indistinguishable from a capable, grounded human partner on your desktop.**

They prioritize mathematical rigor over hype, inspectability over black-box wrappers, and long-term architectural integrity over quick demos. Every intrinsic in [`C-INTRINSICS.md`](C-INTRINSICS.md) and every derivation in [`AYU_COGNITIVE_PAPER.md`](docs/AYU_COGNITIVE_PAPER.md) reflects that standard.

<br />

---

<br />

## Quick Start

**Prerequisites:** Windows 11 (`x86_64`), Python `3.12` (`>=3.12,<3.13`), and [`uv`](https://docs.astral.sh/uv/) (bootstrapped automatically by `ayu.bat`). For complete setup instructions, refer to the [Installation Wiki](https://github.com/AyuGod/ayu/wiki/Getting-Started-and-Installation).

```powershell
git clone https://github.com/AyuGod/ayu.git
cd ayu
.\src\.launcher\ayu.bat   # Bootstraps .venv via uv, initializes .env, fetches models & launches A.Y.U.
```

Alternatively, install and run step-by-step using `uv`:

```powershell
uv sync                   # Create .venv from uv.lock
uv run ayu setup          # Initialize .env and download local speech/vision models
uv run ayu install-global # Optional: register `ayu` globally on PATH
ayu                       # Launch A.Y.U.
```

### Verification & Code Quality

Run the full linting, type-checking, and test suite prior to submitting any changes:

```powershell
ruff check src scripts tests
pyright
pyrefly check
pytest
```

<br />

<details>
<summary><strong>Repository Layout</strong></summary>

<br />

```text
├── C-INTRINSICS.md                  # Catalog of 21 currently implemented human intrinsics
├── F-INTRINSICS.md                  # PR-ready roadmap of 28 upcoming intrinsics & intelligence layers
├── docs/AYU_COGNITIVE_PAPER.md      # Formal mathematical derivations powering src/brain/
├── scripts/                         # Diagnostic utilities, DB init, and Win32 safety audits
├── src/
│   ├── brain/                       # Cognitive engine, proactive awareness, vision & memory vault
│   ├── speech/                      # Full-duplex audio engine, EchoGuard, VAD, filters & tone
│   ├── core/                        # Guardrails, hot-reloaded thresholds/weights, daemon & SQLite safety
│   ├── helpers/                     # ReAct loop runner, cycle breaker & output sentinel
│   ├── providers/ & routers/        # 14-provider LLM gateway, circuit breakers & cascade routing
│   ├── mgc/                         # Message Gateway Core, quarantine & PII/secret scanner
│   ├── tools/                       # 38+ builtin tools, Universal MCP bridge & Job-Object sandboxing
│   ├── actions/ & connections/      # Interactive Globe, Study Guard, Phone ADB, IoT & social bridges
│   ├── dashboard.ts/                # Desktop Studio HUD, overseer supervisor & TypeScript frontend
│   ├── face/                        # Embodied Three.js/WebGL avatar & 50 Hz phonetic lip-sync
│   └── server/                      # Local REST API & Dronzer backend services
└── tests/                           # Cognitive, DSP, provider, MCP, and invariant test suites
```

</details>

<br />

---

<br />

## Contributing & Maintainership

All **Pull Requests**, **Issues**, architectural discussions, and edge-case reports are warmly welcomed. Please review [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`F-INTRINSICS.md`](F-INTRINSICS.md) to find open targets.

If you are interested in becoming a **Maintainer**, or if you are genuinely curious about A.Y.U.'s architecture, internals, and long-term roadmap and would like to discuss where this project is headed, please reach out directly via email:

<div align="center">

<br />

**[theayuchauhan@official@gmail.com](mailto:theayuchauhan@official@gmail.com)**

<br />

</div>

---

<br />

## Star History

<div align="center">

<a href="https://www.star-history.com/#AyuGod/ayu&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=AyuGod/ayu&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=AyuGod/ayu&type=Date" />
   <img alt="A.Y.U. Star History" src="https://api.star-history.com/svg?repos=AyuGod/ayu&type=Date" width="100%" />
 </picture>
</a>

</div>

<br />

---

<br />

<div align="center">

**A.Y.U. — Autonomous System For Unified Intelligence**

<br />

[Wiki](https://github.com/AyuGod/ayu/wiki) &nbsp;&middot;&nbsp;
[Current Intrinsics](C-INTRINSICS.md) &nbsp;&middot;&nbsp;
[Future Roadmap](F-INTRINSICS.md) &nbsp;&middot;&nbsp;
[Cognitive Paper](docs/AYU_COGNITIVE_PAPER.md) &nbsp;&middot;&nbsp;
[Contributing](CONTRIBUTING.md) &nbsp;&middot;&nbsp;
[License](LICENSE.md)

<br />

<sub>
Governed by a proprietary source-available license (<a href="LICENSE.md"><code>LICENSE.md</code></a>) permitting personal, non-commercial use and Pull Requests to this repository only. Redistribution and standalone forks are prohibited.
</sub>

</div>