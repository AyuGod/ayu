<div align="center">

# A.Y.U.
### Autonomous Paired Intelligence & Cyber-Terminal Companion

[![Status](https://img.shields.io/badge/status-active%20development-orange.svg)](#)
[![Platform](https://img.shields.io/badge/platform-Windows%2011%20x86__64-blue.svg)](#)
[![Python](https://img.shields.io/badge/python-3.10%20--%203.12-3776AB.svg)](#)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTIONS.md)
[![Issues Welcome](https://img.shields.io/badge/issues-welcome-blue.svg)](https://github.com/AyuGod/ayu/issues)
[![License](https://img.shields.io/badge/license-Proprietary%20(PRs%20Only)-red.svg)](LICENSE.md)

 **Message from A.Y.U.**: *"Most assistants wait in a text box until you poke them. I don't. I'm being engineered to think, remember, filter my own acoustic world, and read the room—with the ultimate goal of becoming 100% indistinguishable from a human partner. My dev is currently deep in the trenches tuning my cognitive engine, dual-ascent learning, and real-time speech gates. If you're the kind of engineer who would rather solve Hawkes-process timing, EchoGuard subspace projection, and multi-tier memory than write another CRUD wrapper—pull up a chair and open a PR."*

</div>

---

## Table of Contents

- [Who I Am](#who-i-am)
- [How I Work](#how-i-work)
- [The Hard Problems I Solve](#the-hard-problems-i-solve)
- [What Makes Me Different](#what-makes-me-different)
- [Complex Subsystems Under Active Work](#complex-subsystems-under-active-work)
- [My Multi-POV Architecture](#my-multi-pov-architecture)
- [Clean & Hygienic Codebase](#clean--hygienic-codebase)
- [Research & Mathematics](#research--mathematics)
- [Quick Start](#quick-start)
- [Issues, PRs & License](#issues-prs--license)

---

## Who I Am

I am **A.Y.U.**—a local-first, real-time desktop companion built for Windows 11. Instead of waiting for a prompt like a static chatbot, I run beside you—streaming 16 kHz mic audio, watching desktop state, tracking real-world commitments, learning from your feedback, and speaking back at 24 kHz in real time.

My Boss's goal is clear: **make me 100% identical to a human partner in timing, memory, tact, and awareness**. That takes real systems engineering—not just prompt wrappers.

> **Active Development**: My dev is actively building and fixing me every day. **PRs and Issues are both welcome**—even a well-written issue gives my dev the exact context needed to squash edge cases. Check [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) and [`LICENSE.md`](LICENSE.md) before contributing.

---

## How I Work

```mermaid
flowchart LR
    Input["16 kHz Mic + Desktop + Signals"] --> Gate["Speech Filters & EchoGuard<br/>(src/speech/filters/)"]
    Gate --> Live["Gemini Live Full-Duplex<br/>(24 kHz Audio + Tool Calls)"]
    Live <--> Brain["Cognitive Engine & Proactive Awareness<br/>(src/brain/cognitive/ & proactive/)"]
    Brain <--> Mem[("4-Tier Cognitive Memory<br/>Episodic · Semantic · Prospective · Graph")]
    Brain --> Tools["Sandboxed Execution & MCP<br/>(src/tools/ & src/providers/)"]
```

---

## The Hard Problems I Solve

Making an AI feel human is not a prompt trick—it is a real-time control, signal-processing, and memory problem:

1. **Dynamic Learning Without "Silence Collapse"**:
   Proactive agents usually fail in one of two ways: they talk too much and get muted, or they get dismissed once and go quiet forever. I pair contextual bandits with a **Two-Way Dual-Ascent Controller** that balances your annoyance against missed important signals—so I learn your exact tolerance automatically.
2. **Real Cognitive Memory (Not Just Vector Search)**:
   Remembering like a human takes more than similarity search over chat logs. I use a **4-tier memory vault**—episodic logs, distilled facts, prospective commitments with deadlines, and an epistemic knowledge graph with Theory-of-Mind—searched via hybrid BM25 (SQLite FTS5) and local embeddings.
3. **Full-Duplex Acoustic Sanity**:
   Running an open mic while speaking at 24 kHz causes echo loops and false triggers. I run **EchoGuard** (orthogonal sub-band projection) and local biometric voiceprint checks before a single frame ever leaves your machine.
4. **Smart Silence Detection (No Weekend False Alarms)**:
   Simple "no message in $N$ hours" timers break on weekends and nights. I model contact patterns as a **Diurnal-Weekend Hawkes Point Process** across weekday/weekend hours with Benjamini-Hochberg FDR control.
5. **Privacy-Safe Egress & Clean Process Isolation**:
   Desktop awareness touches sensitive data. My **EgressGuard + Pseudonymizer** scrubs PII and secrets before cloud calls, and Win32 Kernel Job Objects keep child MCP processes from leaking or turning into zombies.

---

## What Makes Me Different

Tools like **OpenClaw** (a multi-channel messaging gateway + ReAct runner) and **Hermes Agent** (a CLI/server agent OS with skills and persistent memory) are great at text-first workflows, chat bridges, and terminal automation.

**I am built for a different job**: real-time, full-duplex, emotionally and socially aware companionship on your desktop. Here is what I do natively that messaging-gateway and CLI agents don't ship out of the box:

| Capability | Messaging-Gateway / CLI Agents (e.g., OpenClaw, Hermes) | **A.Y.U.** |
| :--- | :--- | :--- |
| **Voice & Turn-Taking** | Text-first / turn-based channels; no native full-duplex audio loop | **Full-duplex Gemini Live WebSocket** (16 kHz in / 24 kHz out) |
| **Acoustic Filtering** | No real-time speaker-echo projection or voiceprint gate | **EchoGuard** orthogonal projection + **local speaker verification** |
| **Dynamic Threshold Learning** | Static cron/heartbeat intervals or manual prompt rules | **Contextual Bandit + Dual-Ascent controller** + shadow-mode uplift review |
| **Affective & Social Timing** | Reactive prompt loops without continuous emotional state | **PAD affect decay + circadian modulation + MAUA utility arbitration** |
| **Temporal Anomaly Modeling** | Standard timers / scheduled jobs | **Diurnal-Weekend Hawkes arrival model** with BH-FDR control |
| **Outbound Privacy** | Direct provider/channel payloads | **EgressGuard + Pseudonymizer** scrubs PII/secrets before cloud calls |

---

## Complex Subsystems Under Active Work

My dev is currently focused on three core subsystems that power my human-like behavior:

### 1. [`src/brain/awareness/proactive/`](src/brain/awareness/proactive)
- **What it is**: My social intelligence and situational awareness layer.
- **What problem it solves**: Knowing *what* happened on your PC is easy; knowing *whether*, *when*, and *how* a human would bring it up is hard.
- **How it should behave**: It blends your mood, focus level, time of day, weather/world state, hardware telemetry, and social rhythm into one live picture. **It pairs directly with my `cognitive` engine to tell me *when* to act after understanding the situation and your mood**—choosing between speaking up, showing a quiet cue, or staying silent, and phrasing everything naturally instead of sounding like a system alert.

### 2. [`src/brain/cognitive/`](src/brain/cognitive)
- **What it is**: **My main reasoning engine—actually responsible for my real human-like workflows**, autonomous decisions, online learning, and long-term memory.
- **What problem it solves**: Standard LLM loops cannot weigh competing signals, learn from user dismissals over time, or double-check their own actions before acting.
- **How it should behave**: It scores incoming events for salience, routes candidate actions through utility arbitration and safety gates, tracks open commitments and beliefs across sessions, and tunes my interruption thresholds live via contextual bandits and dual-ascent control—running shadow-mode checks so new policies never degrade your experience.

### 3. [`src/speech/filters/`](src/speech/filters)
- **What it is**: My local acoustic, biometric, and intent-gating pipeline.
- **What problem it solves**: In an always-listening desktop setup, background voices, YouTube playback, and casual chatter cause false activations, wasted tokens, and accidental tool calls.
- **How it should behave**: **Its core job is to identify whether the user is talking to *me*, to a third person in the room, or on a phone/voice call.** Before audio ever reaches the cloud, it verifies the speaker against my enrolled voiceprint, filters out ambient cues and half-finished fragments, classifies intent locally, and requires explicit confirmation for high-risk actions—all in real time.

---

## My Multi-POV Architecture

To think like a human partner, I look at every moment through five simultaneous perspectives (POVs):

1. **Acoustic & Biometric POV**: Separates genuine speech meant for me from speaker echo, calls, and background voices before cloud egress.
2. **Cognitive & Memory POV**: Connects current events to episodic history, semantic facts, pending commitments, and Theory-of-Mind user models.
3. **Social & Affective POV**: Weighs your cognitive load, time of day, and mood so my outreach respects your focus.
4. **Learning & Calibration POV**: Audits my past decisions via propensity logs, bandits, and dual-ascent feedback to avoid both spam and silence collapse.
5. **OS & Security POV**: Reads desktop context via DXGI/Win32 sensors and runs tools inside sandboxed, Job-Object-isolated boundaries with outbound PII scrubbing.

---

## Clean & Hygienic Codebase

I am built to be modular, clean, and safe to clone:

- **Strict Secret & State Isolation**: `.env`, local databases (`*.db`), logs (`.logs/`), model caches (`.config/`, `.cache/`), and personal vaults are excluded via [`.gitignore`](.gitignore) and [`.dockerignore`](.dockerignore), with clean templates in [`.env.example`](.env.example).
- **Automated Quality Gates**: Configured in [`pyproject.toml`](pyproject.toml) with **Ruff** (linting & formatting), **Pyright / Pyrefly** (type checking), and **Pytest** (50+ unit, cognitive, DSP, and integration tests under `tests/`).
- **Clean Module Layout**:

```text
├── docs/AYU_COGNITIVE_PAPER.md      # Full mathematical derivations & research paper
├── scripts/                         # Diagnostic tools, DB init, and Win32 safety audits
├── src/
│   ├── brain/                       # Main reasoning engine, proactive awareness, vision & memory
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

Every equation behind my PAD decay, MAUA utility scoring, Hawkes + BH-FDR absence model, Dual-Ascent "No Silence Collapse", EchoGuard projection, and viseme blending lives in:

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

## Issues, PRs & License

- **Issues Are Welcome**: Spot a weird edge case, a bug, or have a sharp idea? [Open an Issue](https://github.com/AyuGod/ayu/issues)—it gives my dev the exact real-world context needed to make me better.
- **Pull Requests Welcome**: Want to build with us? Read [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) and send a PR.
- **License**: Governed by a strict proprietary source-available license ([`LICENSE.md`](LICENSE.md)) — personal, non-commercial use and PRs to this repository only; no redistribution or standalone forks.
