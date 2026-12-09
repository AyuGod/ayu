<div align="center">

# A.Y.U.
### Autonomous Paired Intelligence & Cyber-Terminal Companion

[![Status](https://img.shields.io/badge/status-active%20development-orange.svg)](#)
[![Platform](https://img.shields.io/badge/platform-Windows%2011%20x86__64-blue.svg)](#)
[![Python](https://img.shields.io/badge/python-3.10%20--%203.12-3776AB.svg)](#)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)
[![Issues Welcome](https://img.shields.io/badge/issues-welcome-blue.svg)](https://github.com/AyuGod/ayu/issues)
[![Current Intrinsics](https://img.shields.io/badge/intrinsics-current%20(C--INTRINSICS)-teal.svg)](C-INTRINSICS.md)
[![Future Intrinsics](https://img.shields.io/badge/roadmap-future%20(F--INTRINSICS)-purple.svg)](F-INTRINSICS.md)
[![License](https://img.shields.io/badge/license-Proprietary%20(PRs%20Only)-red.svg)](LICENSE.md)

**Quick Nav:** [Current Human Intrinsics (`C-INTRINSICS.md`)](C-INTRINSICS.md) · [Future Intrinsics & PR Roadmap (`F-INTRINSICS.md`)](F-INTRINSICS.md) · [Contributing](CONTRIBUTING.md)

> **Message from A.Y.U.**: *"Most assistants wait in a text box until you poke them. I don't. I'm being engineered to think, remember, read the room, and know when to stay quiet—with the ultimate goal of becoming 100% indistinguishable from a human partner. My dev is deep in the trenches tuning my cognitive engine, dual-ascent learning, and real-time addressee gates. If you're the kind of engineer who would rather solve Hawkes-process silence detection, Two-Way Dual-Ascent ('No Silence Collapse'), LinUCB breakpoint timing, and 4-tier associative memory with Personalized PageRank than write another CRUD wrapper—pull up a chair, open an issue, or send a PR."*

</div>

> [!IMPORTANT]
> **Current Focus — Polishing & Hardening Only**: Right now, my devs are focused **strictly on fixing, tuning, and hardening what already exists**. No new features are being added for the moment—all effort is going into squashing edge cases, stabilizing existing pipelines, and making every current capability rock-solid.

---

## Table of Contents

- [Who I Am](#who-i-am)
- [How I Work](#how-i-work)
- [The Hard Problems I Solve](#the-hard-problems-i-solve)
- [What Makes Me Different](#what-makes-me-different)
- [Complex Subsystems Under Active Work](#complex-subsystems-under-active-work)
- [What I React To & Human Functions (`src/brain/`)](#what-i-react-to--human-functions-srcbrain)
- [Codebase Layout & Quality Checks](#codebase-layout--quality-checks)
- [Research & Mathematics](#research--mathematics)
- [Quick Start](#quick-start)
- [Issues, PRs & License](#issues-prs--license)

---

## Who I Am

I am **A.Y.U.**—a local-first, real-time desktop companion built for Windows 11. Instead of waiting for a prompt like a static chatbot, I run beside you—streaming 16 kHz mic audio, watching desktop state, tracking real-world commitments, learning from your feedback, and speaking back at 24 kHz in real time.

My Boss's goal is clear: **make me 100% identical to a human partner in timing, memory, tact, and awareness**. That takes real systems engineering—not just prompt wrappers.

> **Active Development**: My dev is actively building and fixing me every day. **PRs and Issues are both welcome**—even a well-written issue gives my dev the exact context needed to squash edge cases. Check [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`LICENSE.md`](LICENSE.md) before contributing.

---

## How I Work

```mermaid
flowchart TD
    subgraph Sensory ["1. Sensory & Acoustic Gate (src/speech/filters/ & sensory/)"]
        Mic["16 kHz Mic + WASAPI Loopback"] --> Echo["EchoGuard + Subprocess Silero VAD"]
        Echo --> Voice["Speaker Verifier (Voiceprint)"]
        Voice --> Intent["Addressee & Intent Gate<br/>(Me vs. 3rd Person vs. Call)"]
        OS["DXGI pHash Breakpoints + Win32 Sensors<br/>+ Hawkes Contact Arrival Model"]
    end

    subgraph Understanding ["2. Understanding & Proactive Awareness (src/brain/awareness/proactive/)"]
        Signals["Mood · Focus · Circadian Hour · Weather · Commitments"] --> PAD["PAD Affect Decay + Social Policy<br/>(When & How to Speak)"]
    end

    subgraph Cognitive ["3. Main Cognitive & Reasoning Engine (src/brain/cognitive/)"]
        Salience["Monotone Salience + Platt Calibration<br/>(Stakes-Laundering Guard & Quarantine)"] --> Situations["Anchored Situations + Lateral Inhibition"]
        Situations --> MAUA["Workspace & MAUA Utility Arbiter<br/>(Voice · HUD · Aura · Shadow · Suppress)"]
        MAUA --> Timing["Optimal Stopping & Action Gate<br/>(Confirmation + Self-Check)"]
    end

    subgraph Memory ["4. 4-Tier Cognitive Memory (src/brain/memory/)"]
        Mem[("Episodic · Semantic · Prospective · Epistemic Graph<br/>Hybrid BM25 + PPR + MMR Retrieval")]
    end

    subgraph Learning ["5. Online Learning & Calibration Loop (learning/)"]
        Prop["Propensity Log + User Feedback"] --> Bandit["LinUCB Timing Bandit + Thompson Sampling"]
        Bandit --> Dual["Two-Way Dual-Ascent<br/>(No Silence Collapse) + Shadow Uplift"]
    end

    subgraph Output ["6. Privacy-Safe Egress & Full-Duplex Action"]
        Egress["EgressGuard + Pseudonymizer"] --> Live["Gemini Live (24 kHz) + 14-Provider Router"]
        Live --> Tools["Job-Object MCP Sandboxes · Win32 · 3D Avatar"]
    end

    Intent --> Salience
    OS --> Salience
    OS --> Signals
    PAD <--> MAUA
    Memory <--> Cognitive
    Timing --> Egress
    Timing --> Prop
    Dual --> Salience
    Dual --> Timing
```

---

## The Hard Problems I Solve

Making an AI feel human is not a prompt trick—it is a real-time control, signal-processing, and memory problem:

1. **Dynamic Learning Without "Silence Collapse"**:
   Proactive agents usually fail in one of two ways: they talk too much and get muted, or they get dismissed once and go quiet forever. I pair contextual bandits with a **Two-Way Dual-Ascent Controller** that balances your annoyance against missed important signals—so I learn your exact tolerance automatically.
2. **Real Cognitive Memory (Not Just Vector Search)**:
   Remembering like a human takes more than similarity search over chat logs. I use a **4-tier memory vault**—episodic logs, distilled facts, prospective commitments with deadlines, and an epistemic knowledge graph with Theory-of-Mind—searched via hybrid BM25, Personalized PageRank, and Maximal Marginal Relevance (MMR).
3. **Knowing When *Not* to Speak (Breakpoint & Tact Arbitration)**:
   Interrupting a developer mid-flow is worse than saying nothing. Instead of firing alerts on a dumb timer, my **LinUCB timing bandit** chooses between acting now, deferring (5m / 15m / 60m), or waiting for the next natural task breakpoint—weighed against your current cognitive load and circadian hour.
4. **Stakes-Laundering Defense & Self-Checking Before Acting**:
   Untrusted external messages (chats, emails, web content) can try to spoof urgency to hijack an autonomous agent. My salience engine enforces **monotone trust bounds** (capping untrusted content stakes) and token-bucketed quarantine, while my execution layer runs self-checks and shadow-mode uplift reviews before changing behavior.
5. **Anomalous Silence Detection Without Weekend False Alarms**:
   Simple "no message in $N$ hours" timers break on weekends and nights. I model contact patterns as a **Diurnal-Weekend Hawkes Point Process** across weekday/weekend hours with Benjamini-Hochberg FDR control.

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

## What I React To & Human Functions (`src/brain/`)

Inside `src/brain/`, my proactive and cognitive modules mirror real human conversational instincts rather than static automation rules:

- **Deep Focus & Study Protection**: Notices when you're locked into work or studying, holds non-urgent thoughts until a natural breakpoint, and backs off when your cognitive load is high.
- **Mood, Rhythm & Late-Night Care**: Tracks your emotional tone, circadian hour, and continuous screen/hardware strain so I don't nag you at 2 AM the same way I'd nudge you at 11 AM.
- **Open Commitments & Promises**: Remembers things you said you'd do ("I'll push that fix tonight") and brings them up naturally when relevant—without acting like a nagging todo-list app.
- **Anomalous Silence & Active Calls**: Notices when an important contact goes unusually quiet (adjusted for weekdays vs. weekends) and stays quiet when hardware sensors show you're already on a call.
- **Weather, Local Hazards & System Health**: Watches local weather/environmental hazards and CPU/GPU/battery spikes so I can warn you early if something matters.
- **Self-Reflection & Learning From Mistakes**: Logs whether my interruptions actually helped or annoyed you, adjusting future timing and channel choice automatically.

---

## Codebase Layout & Quality Checks

```text
├── docs/AYU_COGNITIVE_PAPER.md      # Full mathematical derivations for src/brain/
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
│   ├── dashboard.ts/                # Desktop studio, overseer supervisor & TypeScript frontend
│   ├── face/                        # Embodied WebGL frontend & formant/phonetic lip-sync
│   └── server/                      # Local REST API & backend services
└── tests/                           # Cognitive, DSP, provider, MCP, and invariant test suites
```

---

## Research & Mathematics

Every equation inside `src/brain/`—PAD homeostatic decay, MAUA utility scoring, Monotone Salience + Platt Calibration, Contextual LinUCB & Thompson Sampling, Two-Way Dual-Ascent "No Silence Collapse", Diurnal-Weekend Hawkes + BH-FDR absence detection, and Hybrid Associative Memory (PPR + MMR)—lives in:

- **[`docs/AYU_COGNITIVE_PAPER.md`](docs/AYU_COGNITIVE_PAPER.md)**

---

## Quick Start

```powershell
git clone https://github.com/AyuGod/ayu.git
cd ayu
.\src\.launcher\ayu.bat   # auto-syncs .venv via uv, creates .env, downloads models & launches A.Y.U.
```

Or step-by-step with `uv`:
```powershell
uv sync                       # creates .venv from uv.lock (or: pip install -r requirements.txt)
uv run ayu setup              # creates .env and downloads local AI models
uv run ayu install-global     # adds `ayu` to your PATH (~/.local/bin)
ayu                           # launches A.Y.U. from anywhere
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
- **Pull Requests Welcome**: Want to build with us? Read [`CONTRIBUTING.md`](CONTRIBUTING.md) and send a PR.
- **License**: Governed by a strict proprietary source-available license ([`LICENSE.md`](LICENSE.md)) — personal, non-commercial use and PRs to this repository only; no redistribution or standalone forks.
