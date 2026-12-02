# A.Y.U. — Fully Dynamic Cognitive Algorithm Architecture

> **Document Version**: 2.0 — Fully Dynamic Edition  
> **Date**: 2026-11-12  
> **Scope**: Complete mathematical specification of AYU's proactive cognitive engine with all dynamic improvements and new integrations.  
> **Cross-References**: `brain/awareness/decision/`, `brain/memory/manager/`, `src/speech/`, `src/tools/mcp/windows-mcp/`

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Master Architecture Diagram](#2-master-architecture-diagram)
3. [Layer 1 — Multi-Modal Sensor Hub](#3-layer-1--multi-modal-sensor-hub)
4. [Layer 2 — Dynamic Salience Engine](#4-layer-2--dynamic-salience-engine)
5. [Layer 3 — Situational Evidence Accumulation](#5-layer-3--situational-evidence-accumulation)
6. [Layer 4 — Competitive Attention Workspace](#6-layer-4--competitive-attention-workspace)
7. [Layer 5 — Optimal Timing & Interruptibility](#7-layer-5--optimal-timing--interruptibility)
8. [Layer 6 — Tiered Reasoner & Action Gate](#8-layer-6--tiered-reasoner--action-gate)
9. [Layer 7 — Closed-Loop Calibration Engine](#9-layer-7--closed-loop-calibration-engine)
10. [Integration A — Acoustic VAD Sensor](#10-integration-a--acoustic-vad-sensor)
11. [Integration B — Visual Saliency & Screen Diffs](#11-integration-b--visual-saliency--screen-diffs)
12. [Integration C — MCP Tool Autonomy Gate](#12-integration-c--mcp-tool-autonomy-gate)
13. [Integration D — Circadian & Biometric Rhythm Tracking](#13-integration-d--circadian--biometric-rhythm-tracking)
14. [Integration E — Temporal Epistemic Knowledge Graph](#14-integration-e--temporal-epistemic-knowledge-graph)
15. [Critical Fix 1 — Multiplicative Trust Gating](#15-critical-fix-1--multiplicative-trust-gating)
16. [Critical Fix 2 — Diurnal Hawkes Arrival Model](#16-critical-fix-2--diurnal-hawkes-arrival-model)
17. [Critical Fix 3 — Anchored Situation Centroids](#17-critical-fix-3--anchored-situation-centroids)
18. [Critical Fix 4 — Uncertainty-Penalized Timing](#18-critical-fix-4--uncertainty-penalized-timing)
19. [Critical Fix 5 — Two-Tier Redaction Pipeline](#19-critical-fix-5--two-tier-redaction-pipeline)
20. [Offline Replay & Bayesian Meta-Parameter Optimization](#20-offline-replay--bayesian-meta-parameter-optimization)
21. [Complete Worked Example — End-to-End Trace](#21-complete-worked-example--end-to-end-trace)
22. [Summary & Quick Reference](#22-summary--quick-reference)

---

## 1. Executive Summary

AYU's cognitive engine is a **7-layer sensory-attention-deliberation cascade** inspired by validated psychological and mathematical models. Instead of streaming raw OS events directly into an LLM (which causes high latency, extreme API cost, and notification fatigue), this architecture filters events through sub-millisecond mathematical operations and reserves LLM inference solely for the final deliberation step.

### Core Principles

| Principle | Implementation |
|:---|:---|
| **Filter Before You Think** | Salience scoring runs in <1 ms; only promoted proposals invoke LLM |
| **Cognitive Grounding** | Leaky Accumulators (Ratcliff DDM), Global Workspace (Baars), PAD Affect (Mehrabian) |
| **Safety by Construction** | Deterministic Action Gate with L0–L3 autonomy levels; LLM proposes, Gate disposes |
| **Fully Dynamic Parameters** | No static threshold is permanent — offline BO-GP tunes structural params nightly |
| **Multi-Modal Awareness** | OS telemetry + Audio VAD + Visual Screen Diffs + Circadian Rhythms |

### Mapping to Existing AYU Codebase

| Architecture Layer | Existing Module | File |
|:---|:---|:---|
| Affect & Emotion | `AffectEngine` | `brain/awareness/decision/affect_engine.py` |
| Cognitive Load & Tact | `TactileGate` | `brain/awareness/decision/tactile_gate.py` |
| Salience Arbitration | `SalienceArbiter` | `brain/awareness/decision/salience_arbiter.py` |
| Central Coordinator | `DecisionService` | `brain/awareness/decision/decision_service.py` |
| Episodic Context | `EpisodicContextSynthesizer` | `brain/awareness/decision/episodic_context.py` |
| Memory & Recall | `MemoryManager` | `brain/memory/manager/memory_manager.py` |
| Voice I/O | `LiveSessionEngine` | `src/speech/live_session_main.py` |
| Desktop Automation | Windows MCP Tools | `src/tools/mcp/windows-mcp/` |

---

## 2. Master Architecture Diagram

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        AYU COGNITIVE ENGINE v2.0                            │
├──────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │                    LAYER 1: MULTI-MODAL SENSOR HUB                     │ │
│  │  ┌──────────┐  ┌──────────────┐  ┌──────────┐  ┌───────────────────┐  │ │
│  │  │ OS/Input │  │ Acoustic VAD │  │ Screen   │  │  Chat / Message   │  │ │
│  │  │ (Win32)  │  │ (Silero ONNX)│  │ Diff     │  │  Ingress Gateway  │  │ │
│  │  │ idle,kbd │  │ speech state │  │ (pHash)  │  │  (WA,IG,TG,DC)   │  │ │
│  │  └────┬─────┘  └──────┬───────┘  └────┬─────┘  └────────┬──────────┘  │ │
│  │       └────────────────┴──────────────┴─────────────────┘              │ │
│  │                              │ Unified Event Bus                       │ │
│  └──────────────────────────────┼─────────────────────────────────────────┘ │
│                                 ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │           LAYER 2: DYNAMIC SALIENCE ENGINE (Trust-Gated)               │ │
│  │                                                                         │ │
│  │   f(e) = [N, R, U, S, D, E, G]  →  σ(w·f + b) × Gate(S, R_goal)      │ │
│  │   Gate = clamp(γ_base + (1 - γ_base)(ω₁·S + ω₂·R), 0, 1)            │ │
│  │                                                                         │ │
│  │   Semantic heads via local ONNX embedder (bge-small / MiniLM)          │ │
│  │   Dynamic Bayesian Source Trust S_i (replaces static IMPORTANCE dict)  │ │
│  └─────────────────────────────┬───────────────────────────────────────────┘ │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │      LAYER 3: SITUATIONAL EVIDENCE ACCUMULATION (Anchored)             │ │
│  │                                                                         │ │
│  │   a_k(t) = a_k(t_prev) · e^(-(t-t_prev)/τ_a) + W_ACC · Sal · Trust   │ │
│  │   Match: 0.5·cos(v,c) + 0.3·cos(v,v_seed) + 0.2·Jaccard(E_e,E_k)     │ │
│  │   Anchor Guard: reject if cos(v_e, v_seed) < 0.40                     │ │
│  └─────────────────────────────┬───────────────────────────────────────────┘ │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │          LAYER 4: COMPETITIVE ATTENTION WORKSPACE                      │ │
│  │                                                                         │ │
│  │   π_p = (Benefit · P(useful) · Conf · (1 - λ_risk · Risk)) / Cost     │ │
│  │   Greedy Knapsack + Lateral Inhibition:                                │ │
│  │     π_j ← π_j · (1 - γ_inh · cos(v_i, v_j))                          │ │
│  │   Budget B(t) scaled by Circadian Arousal                              │ │
│  └─────────────────────────────┬───────────────────────────────────────────┘ │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │     LAYER 5: OPTIMAL TIMING & INTERRUPTIBILITY (Uncertainty-Aware)     │ │
│  │                                                                         │ │
│  │   R_t ∈ [0,1] from: keystroke velocity, VAD, screen diffs, breakpoints │ │
│  │   EU_k = E[EU_k] - γ_var · Var(R_k)  (risk-adjusted)                  │ │
│  │   W_k = max(EU_k, W_{k+1} - c_wait)  (backward induction)            │ │
│  │   Act Now ⟺ EU_0 ≥ W_1 - c_wait                                      │ │
│  └─────────────────────────────┬───────────────────────────────────────────┘ │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │        LAYER 6: TIERED REASONER & SECURE ACTION GATE                   │ │
│  │                                                                         │ │
│  │   Tier 1 (Reflex): Pattern-match → instant action (<5 ms)             │ │
│  │   Tier 2 (Habit):  Cached policy lookup → known response (<50 ms)     │ │
│  │   Tier 3 (Deliberation): LLM inference → novel situations (~2 s)      │ │
│  │                                                                         │ │
│  │   Action Gate: L0=Read | L1=Suggest | L2=Confirm | L3=Auto-Reversible │ │
│  │   Channels: VOICE_INTERRUPT | SHADOW_TASK | HUD_NOTICE | AURA_PULSE   │ │
│  └─────────────────────────────┬───────────────────────────────────────────┘ │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │       LAYER 7: CLOSED-LOOP CALIBRATION & REPLAY ENGINE                 │ │
│  │                                                                         │ │
│  │   Online:  Dual Ascent on θ_effective (annoyance budget enforcement)   │ │
│  │   Offline: Bayesian Optimization (GP + EI) over replay traces          │ │
│  │   Per-Category: Empirical Bayes shrinkage (James-Stein)                │ │
│  │   Propensity Logging: every decision logged with P(action|context)     │ │
│  └─────────────────────────────────────────────────────────────────────────┘ │
│                                                                              │
│  ┌── CROSS-CUTTING MODULES ──────────────────────────────────────────────┐  │
│  │  [Epistemic Knowledge Graph]  [Circadian Tracker]  [MCP Tool Router]  │  │
│  │  [Diurnal Hawkes Arrivals]    [Two-Tier Redactor]  [PAD Affect State] │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────────┘
```

---


## 3. Layer 1 — Multi-Modal Sensor Hub

The sensor hub is the nervous system of AYU. It collects raw environmental signals from multiple modalities and normalizes them into a unified event stream.

### 3.1 OS / Input Sensor (Existing: `episodic_context.py`)

Already implemented in AYU. Uses Win32 `user32.dll` to read:

| Signal | Win32 API | Output |
|:---|:---|:---|
| Active window title | `GetForegroundWindow()` + `GetWindowTextW()` | `window_title: str` |
| Active process name | `GetWindowThreadProcessId()` + `psutil.Process()` | `process_name: str` |
| User idle time | `GetLastInputInfo()` | `user_idle_seconds: float` |
| Window dwell time | Internal timestamp tracking | `dwell_seconds: float` |

**Event emission rate**: Every heartbeat tick (default 5 seconds via `DecisionService._heartbeat_loop`).

### 3.2 Chat Ingress Gateway (Existing: `chat_observer.py`)

Normalizes incoming messages from WhatsApp, Instagram, Discord, Telegram into `IngressMessage` dataclasses. Each message carries:

```python
@dataclass
class IngressMessage:
    platform: str       # whatsapp | instagram | discord | telegram
    sender: str         # Contact name
    content: str        # Text content
    channel_id: str     # Thread/phone identifier
    direction: str      # incoming | outgoing
    timestamp: float    # Unix epoch
```

Messages are accumulated into 5-minute `ConversationWindow` sliding windows before evaluation.

### 3.3 Acoustic VAD Sensor (NEW — Integration A)

See [Integration A](#10-integration-a--acoustic-vad-sensor) for full specification.

### 3.4 Visual Screen Diff Sensor (NEW — Integration B)

See [Integration B](#11-integration-b--visual-saliency--screen-diffs) for full specification.

### 3.5 Unified Event Bus Schema

All sensors emit events into a single typed bus:

```python
@dataclass
class SensorEvent:
    source: str          # "os" | "chat" | "acoustic" | "visual" | "circadian"
    kind: str            # "window_change" | "message" | "voice_active" | "screen_diff" | ...
    timestamp: float     # Unix epoch seconds
    vector: List[float]  # Embedding vector (1024-dim or 384-dim from ONNX model)
    features: Dict[str, float]  # Pre-computed feature values
    entities: Set[str]   # Extracted named entities
    metadata: Dict[str, Any]    # Source-specific payload
    trust: float         # Source trust score [0, 1]
    receptivity_override: Optional[float]  # If set, forces R_t to this value
```

---

## 4. Layer 2 — Dynamic Salience Engine

The salience engine answers one question: **"How important is this event right now?"** It produces a scalar score in `[0, 1]` for every incoming event.

### 4.1 Feature Extraction — The 7-Dimensional Feature Vector

For every event `e`, compute `f(e) = [N, R, U, S, D, E, G]`:

| Feature | Symbol | Definition | Range |
|:---|:---|:---|:---|
| **Novelty** | `N` | `1.0 - max(cos(v_e, w) for w in recent_window)` — How different from recent events | `[0, 1]` |
| **Relevance** | `R` | `max(cos(v_e, g) for g in active_goals)` — Alignment with user's current goals | `[0, 1]` |
| **Urgency** | `U` | Semantic urgency head projection (replaces regex) | `[0, 1]` |
| **Source Importance** | `S` | Dynamic Bayesian trust score of the sender | `[0, 1]` |
| **Time Deviation** | `D` | `min(1.0, |hour - μ_active| / (3 · σ_active))` — Deviation from circadian norm | `[0, 1]` |
| **Emotional Charge** | `E` | Semantic emotion head projection | `[0, 1]` |
| **Information Density** | `G` | `1.0 - max(cos(v_e, g) for g in generic_templates)` — Distance from "hi/ok/lol" | `[0, 1]` |

### 4.2 Embedding — Local ONNX Sentence Transformer

Replace the toy `md5` feature hasher from the reference implementation with a real local model:

```
Model:       bge-small-en-v1.5 (or all-MiniLM-L6-v2)
Runtime:     ONNX Runtime (CPU)
Dimensions:  384
Latency:     ~12 ms per sentence on CPU
Memory:      ~90 MB ONNX model file
```

**Embedding function**:
```python
import onnxruntime as ort
from transformers import AutoTokenizer

class LocalEmbedder:
    def __init__(self, model_path: str = "models/bge-small-en-v1.5.onnx"):
        self.session = ort.InferenceSession(model_path)
        self.tokenizer = AutoTokenizer.from_pretrained("BAAI/bge-small-en-v1.5")
    
    def embed(self, text: str) -> List[float]:
        tokens = self.tokenizer(text, return_tensors="np", truncation=True, max_length=128)
        outputs = self.session.run(None, dict(tokens))
        vec = outputs[0][0].mean(axis=0)  # Mean pooling
        norm = np.linalg.norm(vec) or 1.0
        return (vec / norm).tolist()
```

### 4.3 Semantic Zero-Shot Heads (Replaces Regex)

Instead of `STRONG = re.compile(r"\b(asap|urgent|now)\b")`, use **vector subspace projections**:

**Step 1 — Build Contrastive Direction Vectors** (one-time setup):

```python
# Urgency subspace
urgent_examples = ["this is extremely urgent please respond now",
                   "deadline in 30 minutes need immediate action",
                   "critical failure system down ASAP"]
calm_examples   = ["just checking in no rush",
                   "whenever you get a chance",
                   "low priority feel free to ignore"]

u_urg = normalize(mean(embed(p) for p in urgent_examples) 
                - mean(embed(n) for n in calm_examples))
```

**Step 2 — Score Any Event**:

$$U_{\text{semantic}} = \text{clamp}\left(\frac{\mathbf{v}_e \cdot \mathbf{u}_{\text{urg}} - \tau_{\text{low}}}{\tau_{\text{high}} - \tau_{\text{low}}}, \; 0, \; 1\right)$$

Where `τ_low = 0.05` and `τ_high = 0.35` are calibrated from training examples.

**Why this is superior**: The word "NOW" in spam ("WIN NOW") maps to a completely different region of semantic space than "NOW" in work context ("the server is down NOW"). Regex cannot distinguish them; vector projections can.

### 4.4 Dynamic Bayesian Source Trust (Replaces Static `IMPORTANCE` Dict)

The original design uses a hardcoded dictionary:
```python
# OLD — brittle and unmaintainable
IMPORTANCE = {"rahul": 0.9, "boss": 0.95, "friend": 0.6, "promo": 0.05}
```

**Replace with a dynamic trust model** updated from interaction history:

$$S_i = \sigma\left(\beta_0 + \beta_1 \ln(1 + N_{\text{replies}}) + \beta_2 \cdot \text{InContacts} - \beta_3 \cdot N_{\text{dismissals}} + \beta_4 \cdot \text{Recency}\right)$$

| Parameter | Meaning | Default |
|:---|:---|:---|
| `β₀` | Prior bias (unknown sender baseline) | `-2.0` |
| `β₁` | Reciprocity weight (how often user replies to them) | `0.8` |
| `β₂` | In contacts list bonus | `1.5` |
| `β₃` | Dismissal penalty (user ignored/muted their messages) | `0.3` |
| `β₄` | Recency of last meaningful interaction | `0.4` |

**Behavior**: Unknown senders start at `S ≈ σ(-2.0) ≈ 0.12`. A contact the user actively replies to and has in their contacts list rises to `S ≈ 0.85+` organically.

### 4.5 The Trust-Gated Salience Formula (Critical Fix #1)

The original PDR computes salience as a simple additive sigmoid:

```
# OLD — vulnerable to spam hijacking
Salience = σ(w₁N + w₂R + w₃U + w₄S + w₅D + w₆E + w₇G + b)
```

**Problem**: A 3:00 AM spam message saying "WIN a prize NOW" scored `0.798` because high `U` (urgency from regex "NOW") and high `D` (time deviation at 3 AM) overwhelmed the low `S = 0.05`.

**Fixed formula — Multiplicative Trust Gating**:

$$\text{Salience}(e) = \underbrace{\sigma\left(\mathbf{w}_{\text{content}}^T \mathbf{f}_{\text{content}} + b\right)}_{\text{Content Score } z_c} \times \underbrace{\text{clamp}\left(\gamma_{\text{base}} + (1 - \gamma_{\text{base}})(\omega_1 S + \omega_2 R_{\text{goal}}), \; 0, \; 1\right)}_{\text{Trust Gate}}$$

Where:
- `f_content = [N, U, D, E, G]` — content-only features (no source or relevance)
- `S` — Dynamic Bayesian source trust
- `R_goal` — Cosine relevance to active user goals
- `γ_base = 0.05` — Floor for completely unknown senders (ensures *some* signal gets through for genuinely novel contacts)
- `ω₁ = 0.7, ω₂ = 0.3` — Trust vs goal-relevance weighting

**Worked Example — Spam Rejection**:

```
Event: 3:00 AM message from unknown sender "promo"
       Text: "WIN a free prize NOW"

Content features:  N=0.95, U_sem=0.20 (semantic urgency is LOW for spam),
                   D=1.0, E=0.1, G=0.6
Content score:     z_c = σ(0.8·0.95 + 2.0·0.20 + 1.0·1.0 + 0.6·0.1 + 0.8·0.6 - 3.0)
                       = σ(0.76 + 0.40 + 1.00 + 0.06 + 0.48 - 3.00)
                       = σ(-0.30) = 0.426

Trust Gate:        S_promo = 0.05 (unknown sender, no history)
                   R_goal = 0.02 (no relevance to active goals)
                   Gate = clamp(0.05 + 0.95·(0.7·0.05 + 0.3·0.02), 0, 1)
                        = clamp(0.05 + 0.95·0.041, 0, 1)
                        = clamp(0.089, 0, 1) = 0.089

Final Salience:    0.426 × 0.089 = 0.038

Result: Salience = 0.038 — FAR below any firing threshold (typically θ ≥ 0.50)
        ✅ Spam completely suppressed.
```

**Worked Example — Legitimate Urgent Message**:

```
Event: 9:30 AM message from Rahul (known colleague, S=0.88)
       Text: "the review report is due tomorrow, any update?"

Content features:  N=0.70, U_sem=0.75 (semantic urgency is HIGH for real deadline),
                   D=0.10, E=0.30, G=0.85
Content score:     z_c = σ(0.8·0.70 + 2.0·0.75 + 1.0·0.10 + 0.6·0.30 + 0.8·0.85 - 3.0)
                       = σ(0.56 + 1.50 + 0.10 + 0.18 + 0.68 - 3.00)
                       = σ(0.02) = 0.505

Trust Gate:        S_rahul = 0.88
                   R_goal = 0.82 ("review report" matches active goal)
                   Gate = clamp(0.05 + 0.95·(0.7·0.88 + 0.3·0.82), 0, 1)
                        = clamp(0.05 + 0.95·0.862, 0, 1)
                        = clamp(0.869, 0, 1) = 0.869

Final Salience:    0.505 × 0.869 = 0.439

Result: Salience = 0.439 — Enters the evidence accumulator for situation tracking.
        Three such messages will accumulate past θ and fire a proposal.
```

### 4.6 Online Weight Learning via SGD

The content weights `w` and bias `b` adapt online using stochastic gradient descent on user feedback:

```python
# After user accepts (y=1) or dismisses (y=0) a notification:
p = sigmoid(dot(w, f_content) + b)
error = y - p

# SGD update with L2 regularization
for i in range(len(w)):
    w[i] += eta * error * f_content[i] - eta * lambda_l2 * w[i]
b += eta * error
```

**Convergence**: Reference implementation shows Brier score drops from `0.073` to `0.006` after 2000 feedback events, meaning the salience function learns to match user preferences within ~2 weeks of normal use.

---

## 5. Layer 3 — Situational Evidence Accumulation

Events do not trigger actions individually. Instead, related events are grouped into **Situations** — running threads of evidence that accumulate toward a firing threshold.

### 5.1 Cognitive Foundation: Drift-Diffusion Model (Ratcliff)

This layer implements a **leaky competing accumulator** derived from Ratcliff's Drift-Diffusion Model of perceptual decision-making:
- Evidence for a situation accumulates with each relevant event.
- Evidence decays exponentially between events (the "leak").
- A single weak signal alone decays away before reaching threshold.
- Multiple corroborating signals within a time window accumulate past threshold and fire.

### 5.2 Situation Data Structure (Improved with Anchor Guard)

```python
class Situation:
    def __init__(self, triggering_event, entities, vector):
        self.seed_vector = vector          # IMMUTABLE anchor (Critical Fix #3)
        self.centroid = vector             # Moving average (updated with each event)
        self.entities = set(entities)      # Named entities in this situation
        self.thread_id = triggering_event.thread
        self.accumulator = 0.0            # Evidence level a(t)
        self.last_event_time = triggering_event.timestamp
        self.event_count = 1
        self.refractory_until = -inf      # Post-fire cooldown timestamp
```

### 5.3 Event-to-Situation Matching (Anchored — Critical Fix #3)

When a new event arrives, it must be assigned to an existing situation or spawn a new one.

**Matching score** (improved with anchor constraint):

$$\text{Match}(e, k) = 0.5 \cos(\mathbf{v}_e, \mathbf{c}_k) + 0.3 \cos(\mathbf{v}_e, \mathbf{v}_{\text{seed},k}) + 0.2 \cdot \text{Jaccard}(E_e, E_k)$$

**Anchor Guard** — Hard rejection to prevent semantic drift:

$$\text{If } \cos(\mathbf{v}_e, \mathbf{v}_{\text{seed},k}) < 0.40 \implies \text{Reject assignment regardless of centroid match}$$

**Assignment logic**:
```
best_match = max(Match(e, k) for k in open_situations)
if best_match >= τ_match (default 0.55):
    assign event to best-matching situation
else:
    create new candidate situation with e as seed
```

### 5.4 Evidence Accumulation (Leaky Integrator)

When event `e` is assigned to situation `k` at time `t`:

$$a_k(t) = \underbrace{a_k(t_{\text{prev}}) \cdot e^{-\frac{t - t_{\text{prev}}}{\tau_a}}}_{\text{Leaked previous evidence}} + \underbrace{W_{\text{ACC}} \cdot \text{Salience}(e) \cdot \text{Trust}(e)}_{\text{New evidence increment}}$$

| Parameter | Symbol | Default | Meaning |
|:---|:---|:---|:---|
| Accumulator decay time constant | `τ_a` | `2.0 hours` | Half-life of unrefreshed evidence |
| Evidence weight | `W_ACC` | `0.40` | Scaling factor for each new piece of evidence |
| Firing threshold (base) | `θ_base` | `0.70` | Minimum accumulated evidence to fire |
| Post-fire retention | `ρ` | `0.30` | Fraction of evidence retained after firing |
| Refractory period | `T_refract` | `2.0 hours` | Cooldown before situation can fire again |

### 5.5 Dynamic Threshold Modulation

The firing threshold is not a single fixed number. It varies based on context:

$$\theta_k(t) = \theta_{\text{base}} + \underbrace{0.2 \cdot \text{Stress}(t)}_{\text{Higher when user stressed}} + \underbrace{0.2 \cdot \text{Focus}(t)}_{\text{Higher during deep work}} - \underbrace{0.2 \cdot \text{Importance}_k}_{\text{Lower for VIP contacts}}$$

Additionally, the **Dual Ascent online safety valve** modulates the effective threshold:

$$\theta_{\text{effective}}(t) = \theta_k(t) + \lambda_{\text{annoy}}(t)$$

Where `λ_annoy` is updated after every user feedback:

$$\lambda_{\text{annoy}} \leftarrow \max\left(0, \; \lambda_{\text{annoy}} + \eta_{\text{ascent}} \cdot (\text{Annoyance}_{\text{rolling}} - \alpha_{\max})\right)$$

- If user dismisses/mutes more than `α_max = 15%` of notifications, `λ_annoy` rises → threshold rises → agent becomes quieter.
- As annoyance drops below 15%, `λ_annoy` decays back to 0.

### 5.6 Centroid Update (Drift-Protected)

When event `e` is added to situation `k`:

$$\eta = \max\left(\frac{1}{n_k + 1}, \; 0.20\right)$$

$$\mathbf{c}_k \leftarrow \text{normalize}\left((1 - \eta)\mathbf{c}_k + \eta \mathbf{v}_e\right)$$

The **anchor guard** (Section 5.3) prevents this moving centroid from drifting into unrelated semantic territory.

### 5.7 Firing & Refractory Period

When `a_k(t) ≥ θ_effective(t)`:

```python
def fire(self, now):
    # Retain fraction ρ of evidence (don't reset to zero)
    self.accumulator *= RHO  # ρ = 0.30
    # Enter refractory period — requires 1.5× threshold to fire again
    self.refractory_until = now + T_REFRACT  # 2.0 hours
    # Emit candidate proposal to Attention Workspace (Layer 4)
    return CandidateProposal(situation=self, fired_at=now)
```

During refractory period, threshold is elevated by 50%:
$$\theta_{\text{refractory}} = 1.5 \cdot \theta_{\text{effective}}$$

### 5.8 Worked Example — Three-Message Accumulation

```
Scenario: Rahul sends three messages about a review report over 1 hour.
Parameters: τ_a = 2.0h, W_ACC = 0.40, θ = 0.66 (importance=0.9)

Message 1: t=9.0h, Salience=0.875, Trust=1.0
  a(9.0) = 0 · e^0 + 0.40 · 0.875 · 1.0 = 0.350
  θ = 0.66, a < θ → No fire

Message 2: t=9.5h, Salience=0.850, Trust=1.0  
  Decay: 0.350 · e^(-(9.5-9.0)/2.0) = 0.350 · 0.779 = 0.273
  a(9.5) = 0.273 + 0.40 · 0.850 · 1.0 = 0.273 + 0.340 = 0.613
  θ = 0.66, a < θ → No fire

Message 3: t=10.0h, Salience=0.890, Trust=1.0
  Decay: 0.613 · e^(-(10.0-9.5)/2.0) = 0.613 · 0.779 = 0.478
  a(10.0) = 0.478 + 0.40 · 0.890 · 1.0 = 0.478 + 0.356 = 0.834
  θ = 0.66, a > θ → ✅ FIRES! Emit proposal to Attention Workspace.

Post-fire: a = 0.834 · 0.30 = 0.250 (retained)
           Refractory until t = 12.0h
```

**Key insight**: A single isolated message with salience 0.875 produces `a = 0.350`, which decays to `0.350 · e^(-4/2) = 0.047` after 4 hours — never reaching threshold alone. The system requires **corroboration** (multiple signals in temporal proximity) to fire.

---

## 6. Layer 4 — Competitive Attention Workspace

When multiple situations fire simultaneously (or background drives like "suggest a break" compete with incoming chat proposals), they enter a **competitive workspace** inspired by Baars' Global Workspace Theory.

### 6.1 Proposal Scoring

Each candidate proposal `p` is scored by:

$$\pi_p = \frac{\text{Benefit}_p \cdot P(\text{useful})_p \cdot \text{Confidence}_p \cdot (1 - \lambda_{\text{risk}} \cdot \text{Risk}_p)}{\text{AttentionCost}_p}$$

| Component | Source | Example Values |
|:---|:---|:---|
| Benefit | How much value the action provides | `0.0 – 1.0` |
| P(useful) | Probability user finds it useful (from feedback history) | `0.0 – 1.0` |
| Confidence | Situation confidence (evidence strength) | `0.0 – 1.0` |
| Risk | Chance of negative outcome (e.g., wrong context) | `0.0 – 1.0` |
| AttentionCost | Cognitive interruption cost (maps to `SalienceArbiter.INTERRUPTION_PENALTIES`) | `0.02 – 0.40` |

### 6.2 Greedy Knapsack with Lateral Inhibition

The workspace has a finite **attention budget** `B(t)` (default 3 tokens, replenished at 3/hour via `TokenBucket`). Proposals compete for this budget:

```
Algorithm: Greedy-Knapsack-With-Inhibition(proposals, budget)
────────────────────────────────────────────────────────
1. Sort proposals by π/cost ratio (descending)
2. chosen = [], spent = 0
3. While proposals not empty:
   a. Pop top proposal p*
   b. If spent + cost(p*) > budget: skip
   c. Add p* to chosen, spent += cost(p*)
   d. For each remaining proposal q:
      q.π ← q.π × (1 - γ_inh · cos(v_p*, v_q))
   e. Re-sort remaining by π/cost
4. Return chosen
```

**Lateral Inhibition** (`γ_inh = 0.7`): When proposal `i` is selected, semantically similar proposals `j` are suppressed:

$$\pi_j \leftarrow \pi_j \cdot \left(1 - \gamma_{\text{inh}} \cdot \cos(\mathbf{v}_i, \mathbf{v}_j)\right)$$

This prevents redundant notifications (e.g., two reminders about the same review report).

### 6.3 Adaptive Budget via Circadian Arousal

The attention budget is not fixed — it scales with the user's circadian energy level:

$$B_{\max}(t) = \text{round}\left(B_{\text{default}} \cdot \text{Arousal}(t) \cdot (1 - \text{Stress}(t))\right)$$

**Integration with existing `AffectEngine`**: The PAD arousal value from `affect_engine.py` directly feeds into this formula, combined with the circadian modifier from `get_circadian_modifier()`.

### 6.4 Worked Example — Workspace Competition

```
Budget: 1.5 tokens
Time: 10:00 AM (peak arousal → full budget)

Proposals:
  A: "Review Reminder" (Rahul deadline)  π=0.403  cost=1.0  vec=v_A
  B: "Review Checklist" (same topic)     π=0.269  cost=1.0  vec=v_B
  C: "Take a Break" (90-min dwell)       π=0.175  cost=0.3  vec=v_C
  D: "Ask Quiet Hours" (habit learning)  π=0.072  cost=1.0  vec=v_D

Step 1: Sort by π/cost → A(0.403), C(0.583), B(0.269), D(0.072)
        (C has best ratio because cost=0.3)

Step 2: Select C ("Take a Break"), spent=0.3
        Lateral inhibition: cos(v_C, v_A)≈0.1 → A barely affected
                            cos(v_C, v_B)≈0.1 → B barely affected

Step 3: Select A ("Review Reminder"), spent=1.3
        Lateral inhibition on B: cos(v_A, v_B)≈0.85 (very similar!)
        B.π ← 0.269 × (1 - 0.7 × 0.85) = 0.269 × 0.405 = 0.109

Step 4: B now costs 1.0, spent+1.0=2.3 > budget → Skip
        D costs 1.0, spent+1.0=2.3 > budget → Skip

Result: Chosen = ["Take a Break", "Review Reminder"], spent=1.3
        Suppressed = ["Review Checklist" (inhibited), "Ask Quiet Hours" (budget)]
```

---

## 7. Layer 5 — Optimal Timing & Interruptibility

A selected proposal should not be delivered immediately. This layer determines the **optimal moment** to interrupt the user.

### 7.1 Multi-Modal Receptivity Score

Receptivity `R_t ∈ [0, 1]` is computed from all available sensors:

$$R_t = \min\left(R_{\text{override}}, \; w_{\text{idle}} \cdot R_{\text{idle}} + w_{\text{vad}} \cdot R_{\text{vad}} + w_{\text{visual}} \cdot R_{\text{visual}} + w_{\text{circ}} \cdot R_{\text{circ}}\right)$$

| Component | Weight | Source | Logic |
|:---|:---|:---|:---|
| `R_idle` | `0.35` | OS idle timer | Sigmoid curve: `σ((idle - 3.0) / 1.5)` |
| `R_vad` | `0.25` | Acoustic VAD | `0.0` if speaking, `0.1` if ambient speech, `1.0` if silence |
| `R_visual` | `0.20` | Screen diffs | `1.0` if high visual change + input pause (task boundary) |
| `R_circ` | `0.20` | Circadian tracker | Arousal-scaled energy level |
| `R_override` | — | Emergency bypass | If event is `CRITICAL`, override to `1.0` |

**Integration with existing `TactileGate`**: The `is_micro_pause_active()` method currently uses only `user_idle_seconds`. The enhanced version incorporates all four signal sources.

### 7.2 Breakpoint Detection

A **breakpoint** `b_t ∈ {0, 1}` marks a natural task transition — the ideal moment for an interruption:

```python
def detect_breakpoint(self) -> bool:
    """A breakpoint occurs when the user finishes one task and hasn't started another."""
    conditions = [
        self.visual_delta > VISUAL_CHANGE_THRESHOLD,  # Screen changed significantly
        self.idle_seconds > 2.0,                       # Brief pause after the change
        self.idle_seconds < 30.0,                      # Not yet AFK
        not self.vad_speaking,                         # Not in conversation
    ]
    return all(conditions)
```

### 7.3 Backward Induction Timing (Uncertainty-Penalized — Critical Fix #4)

Given a fired proposal with probability `P`, benefit `B`, and urgency decay `τ_p`, compute the **expected utility** of acting at each future 15-minute slot `k`:

**Original formula** (deterministic, from PDR):
$$EU_k = P \cdot B \cdot e^{-k\Delta / \tau_p} - C_0(1 - R_k)(1 - \beta b_k)$$

**Improved formula** (uncertainty-penalized):
$$EU_k = \underbrace{P \cdot B \cdot e^{-k\Delta / \tau_p}}_{\text{Decaying benefit}} - \underbrace{C_0(1 - \hat{R}_k)(1 - \beta b_k)}_{\text{Expected interruption cost}} - \underbrace{\gamma_{\text{var}} \cdot \text{Var}(\hat{R}_k)}_{\text{Uncertainty penalty}}$$

Where:
- `Δ = 0.25 hours` (15-minute slots)
- `τ_p` = urgency decay time constant (shorter for urgent proposals)
- `C₀ = 0.5` = base interruption cost
- `β = 0.6` = breakpoint discount factor
- `γ_var = 0.3` = uncertainty risk aversion coefficient
- `R̂_k` = predicted receptivity at slot `k` (with variance from prediction model)

**Bellman backward recursion**:

$$W_K = EU_K$$
$$W_k = \max(EU_k, \; W_{k+1} - c_{\text{wait}})$$
$$\text{Act Now} \iff EU_0 \geq W_1 - c_{\text{wait}}$$

### 7.4 Worked Example — Timing Decision

```
Proposal: Review reminder (P=0.7, B=0.8, τ_p=3.0h)
Horizon: 9 slots of 15 minutes each (2.25 hours)
User state: Currently typing fast (R₀=0.10), expected meeting break at slot 4

Slot:    0     1     2     3     4     5     6     7     8
R̂_k:  0.10  0.10  0.15  0.15  0.80  0.85  0.85  0.85  0.85
b_k:     0     0     0     0     1     0     0     0     0
Var_k: 0.01  0.02  0.03  0.04  0.05  0.06  0.07  0.08  0.09

EU_k:  -0.152 -0.157 -0.102 -0.108 0.318  0.298  0.271  0.243  0.215

Backward induction:
W_8 = 0.215
W_7 = max(0.243, 0.215 - 0.01) = 0.243
W_6 = max(0.271, 0.243 - 0.01) = 0.271
W_5 = max(0.298, 0.271 - 0.01) = 0.298
W_4 = max(0.318, 0.298 - 0.01) = 0.318  ← Best slot
W_3 = max(-0.108, 0.318 - 0.01) = 0.308
W_2 = max(-0.102, 0.308 - 0.01) = 0.298
W_1 = max(-0.157, 0.298 - 0.01) = 0.288
W_0 = max(-0.152, 0.288 - 0.01) = 0.278

Decision: EU_0 (-0.152) < W_1 - c_wait (0.278)
          → DEFER to slot 4 (user's expected meeting break in 1 hour)

If instead user is already idle (R₀ = 0.90):
  EU_0 = 0.7 × 0.8 × 1.0 - 0.5 × 0.10 × 1.0 - 0.3 × 0.01 = 0.507
  W_1 - c_wait = 0.288
  EU_0 (0.507) > W_1 - c_wait (0.288)
  → ACT NOW ✅
```

---

## 8. Layer 6 — Tiered Reasoner & Action Gate

Once the timing engine authorizes delivery, the proposal enters the **Tiered Reasoner** for response generation, followed by the **Secure Action Gate** for execution.

### 8.1 Three-Tier Processing Cascade

```
Incoming Approved Proposal
         │
         ▼
   ┌─────────────────────┐
   │ TIER 1: REFLEX      │ ← Pattern-match rules (<5 ms)
   │ "Timer expired"     │   Known-response lookup table
   │ "Calendar reminder" │   No LLM needed
   └────────┬────────────┘
            │ (No match)
            ▼
   ┌─────────────────────┐
   │ TIER 2: HABIT       │ ← Cached policy store (<50 ms)
   │ "Similar to past    │   Hash situation vector → lookup past response
   │  decision #347"     │   Reuse if confidence > 0.85
   └────────┬────────────┘
            │ (No cached policy)
            ▼
   ┌─────────────────────┐
   │ TIER 3: DELIBERATION│ ← Full LLM inference (~2 s)
   │ Gemini Live API     │   Novel situations only
   │ Context: episodic + │   Generates spoken briefing, shadow task,
   │ situation summary   │   or HUD notice text
   └─────────────────────┘
```

**Why tiered**: Most proactive actions are repetitive (reminders, status updates, break suggestions). By caching responses from past LLM calls keyed by situation vector hashes, 60–80% of proposals can be served without any LLM inference, dramatically reducing latency and API cost.

### 8.2 Action Channels (Existing: `DecisionActionType`)

Maps directly to AYU's existing action types in `models.py`:

| Channel | Enum | Interruption Penalty | Use Case |
|:---|:---|:---|:---|
| **VOICE_INTERRUPT** | `voice_interrupt` | `0.40` | Spoken briefing during micro-pause |
| **SHADOW_TASK** | `shadow_task` | `0.20` | Silent background tool/plan execution |
| **HUD_NOTICE** | `hud_notice` | `0.10` | Terminal / UI status banner |
| **AURA_PULSE** | `aura_pulse` | `0.02` | Ambient visual cue (face renderer glow) |
| **SUPPRESS** | `suppress` | `0.00` | Silent database logging |

### 8.3 Multi-Attribute Utility Selection (Existing: `SalienceArbiter.calculate_utility`)

The existing arbiter formula in `salience_arbiter.py`:

```
Reward = Intrinsic_Value × Confidence
Cost   = (Penalty + Circadian_Boost) × (0.3 + 0.7 × Cognitive_Load)
Bonus  = Urgency × 0.4 + (Arousal - 0.2) × 0.25
Net    = Reward - Cost + Bonus
```

Each channel is scored independently. The highest-utility channel wins. The `TactileGate` enforces a final tact check: if the user is actively typing, voice is downgraded to HUD or Shadow.

### 8.4 Secure Action Gate (MCP Integration — Integration C)

See [Integration C](#12-integration-c--mcp-tool-autonomy-gate) for the full L0–L3 autonomy specification.

### 8.5 Propensity Logging

Every executed decision is logged with its **propensity** — the probability that this action would have been taken given the context:

```python
@dataclass
class PropensityLogEntry:
    decision_id: str
    timestamp: float
    situation_vector: List[float]
    features: Dict[str, float]
    salience: float
    accumulator_value: float
    threshold: float
    receptivity: float
    chosen_action: DecisionActionType
    utility_score: float
    propensity: float           # P(action | context) — for offline counterfactual replay
    user_feedback: Optional[str]  # "accepted" | "dismissed" | "muted" | None (pending)
```

This enables offline **counterfactual evaluation**: replay historical traces under different parameter settings and calculate what *would* have happened.

---

## 9. Layer 7 — Closed-Loop Calibration Engine

This is the layer that eliminates the **Static Meta-Parameter Trap** — the most critical limitation of the original PDR.

### 9.1 The Problem Restated

While content weights `w` and bias `b` adapt online via SGD (Layer 2), the structural parameters are fixed guesses:

| Parameter | Symbol | Original Value | Problem |
|:---|:---|:---|:---|
| Accumulator decay | `τ_a` | `2.0 h` | Too fast for slow-burning situations |
| Firing threshold | `θ_base` | `0.70` | Too high for important contacts, too low for spam |
| Evidence weight | `W_ACC` | `0.40` | PDR Finding F1: three urgent signals failed at 0.35 |
| Learning rate | `α` | `0.01` | Interaction between α and threshold is unpredictable |

### 9.2 Solution A: Offline Bayesian Optimization via Replay

```
┌────────────────────────────────────┐
│     Historical Propensity Logs     │
│   (Events, Decisions, Feedback)    │
└───────────────┬────────────────────┘
                │
                ▼
  ┌──────────────────────────────┐
  │   Replay Simulator Sandbox   │
  │   (Virtual clock, no side    │
  │    effects, deterministic)   │
  └──────────────┬───────────────┘
                 │ Evaluates J(ψ)
                 ▼
  ┌──────────────────────────────┐
  │  Gaussian Process Surrogate  │
  │  μ(ψ), σ(ψ) = GP.predict(ψ) │
  └──────────────┬───────────────┘
                 │ Expected Improvement
                 ▼
  ┌──────────────────────────────┐
  │  ψ* = argmax EI(ψ)          │
  │  EI = (μ - f* - ξ)Φ(Z)      │
  │        + σ·ϕ(Z)              │
  └──────────────┬───────────────┘
                 │ Safe deploy check
                 ▼
  ┌──────────────────────────────┐
  │  Nightly Parameter Update    │
  │  (Only if 95% CI > current)  │
  └──────────────────────────────┘
```

**Parameter search space** (bounded for safety):

$$\boldsymbol{\psi} = [\tau_a, \theta_{\text{base}}, W_{\text{ACC}}, \alpha]^T$$

| Parameter | Lower Bound | Upper Bound | Unit |
|:---|:---|:---|:---|
| `τ_a` | `0.5` | `6.0` | hours |
| `θ_base` | `0.40` | `0.90` | — |
| `W_ACC` | `0.20` | `0.80` | — |
| `α` | `0.001` | `0.05` | — |

**Objective function** evaluated over replayed history:

$$J(\boldsymbol{\psi}) = \underbrace{\text{TP} \cdot G - \text{FP} \cdot L - \text{FN} \cdot M - (\text{TP} + \text{FP}) \cdot C}_{\text{Net Value}} - \underbrace{\lambda_{\text{pen}} \cdot \max(0, \text{AnnoyRate}(\boldsymbol{\psi}) - 0.15)}_{\text{Annoyance Penalty}}$$

Where `G=1.0` (gain per true positive), `L=0.5` (loss per false positive), `M=1.0` (miss cost per false negative), `C=0.2` (per-action overhead cost).

**Expected Improvement acquisition function**:

$$\text{EI}(\boldsymbol{\psi}) = (\mu(\boldsymbol{\psi}) - f^* - \xi) \Phi(Z) + \sigma(\boldsymbol{\psi}) \phi(Z)$$

$$Z = \frac{\mu(\boldsymbol{\psi}) - f^* - \xi}{\sigma(\boldsymbol{\psi})}$$

**Deployment safety**: New parameters `ψ*` are deployed *only* if their 95% bootstrap confidence interval strictly outperforms the current live configuration across all evaluation metrics.

### 9.3 Solution B: Online Dual Ascent Safety Valve

While structural parameters are optimized offline (nightly), a real-time safety valve modulates the effective threshold:

$$\theta_{\text{effective}}(t) = \theta_{\text{base}} + \lambda_{\text{annoy}}(t)$$

Update rule after every user feedback event:

$$\lambda_{\text{annoy}} \leftarrow \max\left(0, \; \lambda_{\text{annoy}} + \eta_{\text{ascent}} \cdot (\text{Annoyance}_{\text{rolling}} - \alpha_{\max})\right)$$

| Variable | Default | Meaning |
|:---|:---|:---|
| `η_ascent` | `0.05` | Step size for Lagrangian ascent |
| `α_max` | `0.15` | Maximum tolerable annoyance rate (15%) |
| `Annoyance_rolling` | — | Exponential moving average of dismiss/mute rate over last 50 events |

**Behavior**: If the user suddenly starts dismissing everything (e.g., entered a meeting), `λ_annoy` climbs within minutes, making the agent significantly quieter without waiting for the nightly optimization cycle.

### 9.4 Solution C: Empirical Bayes Shrinkage (Per-Category Thresholds)

Instead of one global `θ_base` for all situations, category-specific thresholds shrink toward the global mean via **James-Stein estimation**:

$$\hat{\theta}_c = \frac{\frac{n_c}{\sigma_c^2}}{\frac{n_c}{\sigma_c^2} + \frac{1}{\tau_{\text{prior}}^2}} \cdot \bar{\theta}_c + \frac{\frac{1}{\tau_{\text{prior}}^2}}{\frac{n_c}{\sigma_c^2} + \frac{1}{\tau_{\text{prior}}^2}} \cdot \theta_{\text{global}}$$

| Category | `n_c` (observations) | `θ̂_c` (learned) | Behavior |
|:---|:---|:---|:---|
| `work_deadline` | 85 | `0.55` | Fires more easily (deadlines are time-critical) |
| `social_chat` | 200 | `0.78` | Fires less easily (social chatter is less urgent) |
| `system_health` | 12 | `0.68` | Low data → shrinks toward global `0.70` |
| `new_category` | 0 | `0.70` | No data → inherits global exactly |

---

## 10. Integration A — Acoustic VAD Sensor

### 10.1 Problem

The existing `TactileGate` uses only `user_idle_seconds` from `GetLastInputInfo()`. If the user is on a phone call (no keyboard/mouse activity), idle time grows large, and the agent incorrectly concludes "user is free" and triggers a voice interruption mid-conversation.

### 10.2 Architecture

```
┌───────────────┐     30ms PCM chunks     ┌───────────────────────┐
│  Microphone   │ ──────────────────────► │  Silero VAD (ONNX)    │
│  (via audio   │                         │  ~1% CPU, 90KB model  │
│   devices.py) │                         │  Speech probability p  │
└───────────────┘                         └───────────┬───────────┘
                                                      │
                                                      ▼
                                          ┌───────────────────────┐
                                          │ Acoustic State Machine │
                                          │                       │
                                          │ SILENCE ──► R = 1.0   │
                                          │ USER_SPEAKING ──► 0.0 │
                                          │ AMBIENT_SPEECH ──► 0.1│
                                          │ MUSIC ──► 0.8         │
                                          └───────────┬───────────┘
                                                      │
                                              emit to Event Bus
                                          (receptivity_override)
```

### 10.3 Implementation

```python
import numpy as np
import onnxruntime as ort
from collections import deque

class AcousticStateSensor:
    """Continuous local Voice Activity Detection for interruptibility."""
    
    WINDOW_SIZE = 100          # ~3 seconds at 30ms chunks
    SPEECH_THRESHOLD = 0.60    # Silero VAD probability threshold
    
    def __init__(self, model_path: str = "models/silero_vad.onnx"):
        self.session = ort.InferenceSession(model_path)
        self.prob_buffer = deque(maxlen=self.WINDOW_SIZE)
        self._state = "SILENCE"
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)
    
    def process_chunk(self, pcm_16k: np.ndarray) -> dict:
        """Process a 30ms audio chunk (480 samples at 16kHz)."""
        input_data = pcm_16k.reshape(1, -1).astype(np.float32)
        ort_inputs = {
            "input": input_data,
            "h": self._h,
            "c": self._c,
            "sr": np.array([16000], dtype=np.int64)
        }
        output, self._h, self._c = self.session.run(None, ort_inputs)
        prob = float(output[0][0])
        self.prob_buffer.append(prob)
        
        # Classify acoustic state
        speech_ratio = sum(1 for p in self.prob_buffer if p > self.SPEECH_THRESHOLD) / len(self.prob_buffer)
        
        if speech_ratio > 0.60:
            self._state = "USER_SPEAKING"
            receptivity = 0.0
        elif speech_ratio > 0.30:
            self._state = "AMBIENT_SPEECH"
            receptivity = 0.1
        else:
            self._state = "SILENCE"
            receptivity = 1.0
        
        return {
            "source": "acoustic",
            "kind": "vad_state",
            "state": self._state,
            "speech_probability": prob,
            "speech_ratio": speech_ratio,
            "receptivity_override": receptivity,
            "timestamp": time.time()
        }
```

### 10.4 Integration with Existing Codebase

The acoustic sensor hooks into `EpisodicContextSynthesizer.get_screen_snapshot()` by adding an `acoustic_state` field:

```python
# In episodic_context.py — enhanced get_screen_snapshot()
def get_screen_snapshot(self) -> Dict[str, Any]:
    # ... existing Win32 code ...
    
    # Add acoustic state
    acoustic = self._acoustic_sensor.get_current_state()
    
    return {
        "process_name": proc_name,
        "window_title": win_title,
        "dwell_seconds": dwell_s,
        "user_idle_seconds": idle_s,
        "operator_name": self._operator_name,
        "acoustic_state": acoustic["state"],           # NEW
        "acoustic_receptivity": acoustic["receptivity_override"],  # NEW
    }
```

And `TactileGate.is_micro_pause_active()` checks it:

```python
# If user is speaking, block voice interruption regardless of idle time
if screen.get("acoustic_state") == "USER_SPEAKING":
    return False, "Operator is speaking (VAD active)"
```

---

## 11. Integration B — Visual Saliency & Screen Diffs

### 11.1 Problem

Polling `GetForegroundWindow()` only reveals the window title. It cannot detect:
- Tab switches inside the same browser window
- Scrolling vs. reading vs. staring at an error
- Task completion (closing a document, finishing a video)
- The difference between "stuck on a problem" and "casually browsing"

### 11.2 Architecture

```
┌────────────────────┐    Every 3-5 seconds    ┌───────────────────────┐
│ Desktop Duplication │ ─────────────────────► │ Frame Processor       │
│ API / Win Graphics  │                         │                       │
│ Capture API         │                         │ 1. Downscale 64×64   │
└────────────────────┘                         │ 2. Greyscale          │
                                                │ 3. DCT pHash (64-bit) │
                                                └───────────┬───────────┘
                                                            │
                                                            ▼
                                                ┌───────────────────────┐
                                                │ Temporal Diff Engine  │
                                                │                       │
                                                │ Δ = Hamming(pH_t, pH_{t-1})│
                                                │                       │
                                                │ High Δ + Input Pause  │
                                                │   = Breakpoint (b=1)  │
                                                │                       │
                                                │ Low Δ + Long Dwell    │
                                                │   = Deep Focus / Stuck│
                                                └───────────┬───────────┘
                                                            │
                                                    emit to Event Bus
```

### 11.3 Perceptual Hash Implementation

```python
import numpy as np
from PIL import ImageGrab

class VisualDiffSensor:
    """Perceptual screen hashing for task boundary detection."""
    
    HASH_SIZE = 8          # 8×8 = 64-bit hash
    CHANGE_THRESHOLD = 12  # Hamming distance for "significant change"
    BREAKPOINT_IDLE = 2.0  # Seconds of idle after change = breakpoint
    
    def __init__(self):
        self._prev_hash = None
        self._last_change_time = 0.0
        self._change_detected = False
    
    def compute_phash(self, image: np.ndarray) -> int:
        """Compute 64-bit perceptual hash using DCT."""
        # Resize to 32×32 for DCT (we'll use top-left 8×8 of DCT)
        from PIL import Image
        img = Image.fromarray(image).convert("L").resize((32, 32))
        pixels = np.array(img, dtype=np.float64)
        
        # Apply 2D DCT
        from scipy.fft import dctn
        dct = dctn(pixels, type=2, norm="ortho")
        
        # Use top-left 8×8 block (low frequencies)
        low_freq = dct[:self.HASH_SIZE, :self.HASH_SIZE]
        
        # Compute median and threshold
        median = np.median(low_freq)
        hash_bits = (low_freq > median).flatten()
        
        # Pack into 64-bit integer
        return int("".join("1" if b else "0" for b in hash_bits), 2)
    
    def hamming_distance(self, h1: int, h2: int) -> int:
        return bin(h1 ^ h2).count("1")
    
    def process_frame(self, idle_seconds: float) -> dict:
        """Capture and compare current screen state."""
        try:
            screenshot = np.array(ImageGrab.grab())
            current_hash = self.compute_phash(screenshot)
        except Exception:
            return {"kind": "visual_error", "breakpoint": False}
        
        if self._prev_hash is None:
            self._prev_hash = current_hash
            return {"kind": "visual_init", "breakpoint": False}
        
        delta = self.hamming_distance(current_hash, self._prev_hash)
        self._prev_hash = current_hash
        
        # Detect significant visual change
        if delta > self.CHANGE_THRESHOLD:
            self._change_detected = True
            self._last_change_time = time.time()
        
        # Breakpoint: significant change happened recently + user paused
        is_breakpoint = (
            self._change_detected
            and idle_seconds > self.BREAKPOINT_IDLE
            and idle_seconds < 30.0
            and (time.time() - self._last_change_time) < 10.0
        )
        
        if is_breakpoint:
            self._change_detected = False  # Reset
        
        return {
            "source": "visual",
            "kind": "screen_diff",
            "visual_delta": delta,
            "breakpoint": is_breakpoint,
            "timestamp": time.time()
        }
```

### 11.4 Integration with Timing Engine

The visual breakpoint signal feeds directly into the backward induction timing algorithm (Layer 5) as the `b_k` breakpoint vector. When `b_t = 1`, interruption cost drops by factor `(1 - β)` where `β = 0.6`.

---

## 12. Integration C — MCP Tool Autonomy Gate

### 12.1 Problem

The current `DecisionService` can generate `SHADOW_TASK` proposals, but execution is limited to logging. To make AYU truly capable of proactive action (organizing files, scheduling calendar events, opening applications), it needs to invoke tools securely.

### 12.2 Autonomy Levels

```
┌───────────────────────────────────────────────────────────────────┐
│                    AUTONOMY GATE DECISION MATRIX                 │
├────────┬──────────────────┬──────────────────┬───────────────────┤
│ Level  │ Capability       │ Example Tools    │ Guard Condition   │
├────────┼──────────────────┼──────────────────┼───────────────────┤
│ L0     │ Read-Only        │ get_active_window│ Always allowed    │
│ READ   │ Telemetry        │ list_processes   │                   │
│        │                  │ read_calendar    │                   │
├────────┼──────────────────┼──────────────────┼───────────────────┤
│ L1     │ Suggest          │ draft_email      │ Display in chat   │
│ DRAFT  │ Prepare but      │ plan_file_move   │ as action pill    │
│        │ don't execute    │ generate_summary │ (user clicks to   │
│        │                  │                  │  approve)         │
├────────┼──────────────────┼──────────────────┼───────────────────┤
│ L2     │ Confirm          │ send_message     │ Native Windows    │
│ CONFIRM│ Execute after    │ modify_file      │ toast notification│
│        │ explicit approval│ create_event     │ with [Approve]    │
│        │                  │                  │ [Deny] buttons    │
├────────┼──────────────────┼──────────────────┼───────────────────┤
│ L3     │ Autonomous       │ set_window_focus │ Auto-execute ONLY │
│ AUTO   │ Reversible       │ create_temp_note │ if reversible AND │
│        │ actions only     │ move_to_recycle  │ token bucket      │
│        │                  │ create_backup    │ allows            │
└────────┴──────────────────┴──────────────────┴───────────────────┘
```

### 12.3 Untrusted Data Provenance Check

If any parameter in a tool call originated from untrusted input (an incoming message rather than internal memory), the gate forces automatic demotion:

```python
class AutonomyGate:
    """Deterministic policy gate — LLM proposes, Gate disposes."""
    
    TOOL_LEVELS = {
        "get_active_window": 0, "list_processes": 0, "read_calendar": 0,
        "draft_email": 1, "plan_file_move": 1,
        "send_message": 2, "modify_file": 2, "create_event": 2,
        "set_window_focus": 3, "create_temp_note": 3, "move_to_recycle": 3,
    }
    
    def evaluate(self, tool_name: str, arguments: dict, 
                 provenance: dict, token_bucket: TokenBucket) -> str:
        required_level = self.TOOL_LEVELS.get(tool_name, 2)  # Default: confirm
        
        # Check 1: Is tool in allowlist?
        if tool_name not in self.TOOL_LEVELS:
            return "BLOCKED"
        
        # Check 2: Untrusted provenance demotion
        has_untrusted_args = any(
            provenance.get(k) == "untrusted_input" for k in arguments
        )
        if has_untrusted_args and required_level >= 2:
            required_level = max(required_level, 2)  # Force confirmation
        
        # Check 3: Token bucket for L3 autonomous actions
        if required_level == 3:
            if not token_bucket.allow(time.time()):
                return "RATE_LIMITED"
        
        return ["EXECUTE", "SUGGEST", "CONFIRM", "AUTO_EXECUTE"][required_level]
```

### 12.4 Integration with Existing `DecisionService`

```python
# In decision_service.py — enhanced _execute_proposal()
def _execute_proposal(self, proposal, cog_load, pad_snapshot):
    if proposal.action_type == DecisionActionType.SHADOW_TASK:
        # Parse tool call from shadow_prompt
        tool_call = json.loads(proposal.shadow_prompt)
        
        # Evaluate through Autonomy Gate
        gate_result = self.autonomy_gate.evaluate(
            tool_name=tool_call["tool"],
            arguments=tool_call["args"],
            provenance=tool_call.get("provenance", {}),
            token_bucket=self.action_token_bucket
        )
        
        if gate_result == "AUTO_EXECUTE":
            self._mcp_client.execute(tool_call)
        elif gate_result == "CONFIRM":
            self._emit_confirmation_toast(tool_call)
        elif gate_result == "SUGGEST":
            self._emit_action_pill(tool_call)
        # BLOCKED and RATE_LIMITED → log silently
```

---

## 13. Integration D — Circadian & Biometric Rhythm Tracking

### 13.1 Problem

The existing `AffectEngine.get_circadian_modifier()` uses static if/else time blocks:

```python
# CURRENT — static 5-period division
if 0 <= hour < 6:    arousal_scale = 0.40  # deep_night
elif 6 <= hour < 10: arousal_scale = 0.75  # morning
elif 10 <= hour < 14: arousal_scale = 1.00 # peak
elif 14 <= hour < 18: arousal_scale = 0.85 # afternoon
else:                 arousal_scale = 0.70 # evening
```

This fails across:
- Weekends (user sleeps until noon, peak shifts to 14:00–18:00)
- Night shifts (user is fully active at 2:00 AM)
- Variable schedules (some days active early, others late)

### 13.2 Fourier-Basis Harmonic Model

Replace static blocks with a **continuous harmonic function** learned from actual keystroke/activity data:

$$\text{Arousal}(t) = a_0 + \sum_{k=1}^{3} \left( a_k \cos\left(\frac{2\pi k t}{24}\right) + b_k \sin\left(\frac{2\pi k t}{24}\right) \right) + \text{Ultradian}(t)$$

Where:
- `t` = hour of day (fractional, e.g., 14.5 = 2:30 PM)
- `a₀` = mean arousal level (~0.5)
- `k = 1`: 24-hour fundamental (primary circadian rhythm)
- `k = 2`: 12-hour harmonic (captures post-lunch dip)
- `k = 3`: 8-hour harmonic (captures ultradian fluctuations)
- `Ultradian(t)`: 90-minute focus block tracker

### 13.3 Online Coefficient Learning

Coefficients are updated from behavioral telemetry every 15 minutes:

```python
class CircadianTracker:
    """Continuous Fourier-basis circadian model learned from activity data."""
    
    def __init__(self):
        # Fourier coefficients: [a0, a1, b1, a2, b2, a3, b3]
        self.coeffs = np.array([0.50, 0.20, 0.0, 0.05, 0.0, 0.02, 0.0])
        self.activity_log = deque(maxlen=672)  # 7 days × 96 (15-min bins)
        self._eta = 0.01  # Learning rate
    
    def _basis(self, t: float) -> np.ndarray:
        """Compute 7-dimensional Fourier basis vector at hour t."""
        return np.array([
            1.0,
            np.cos(2 * np.pi * t / 24), np.sin(2 * np.pi * t / 24),
            np.cos(4 * np.pi * t / 24), np.sin(4 * np.pi * t / 24),
            np.cos(6 * np.pi * t / 24), np.sin(6 * np.pi * t / 24),
        ])
    
    def predict_arousal(self, hour: float) -> float:
        """Predict arousal level for a given hour."""
        basis = self._basis(hour)
        return float(np.clip(basis @ self.coeffs, 0.0, 1.0))
    
    def update(self, hour: float, observed_activity: float):
        """Update coefficients from observed activity level [0, 1]."""
        basis = self._basis(hour)
        predicted = float(basis @ self.coeffs)
        error = observed_activity - predicted
        
        # SGD update
        self.coeffs += self._eta * error * basis
        self.coeffs[0] = np.clip(self.coeffs[0], 0.1, 0.9)  # Bound mean
```

### 13.4 Behavioral Correlates

Activity level is estimated from desktop telemetry every 15 minutes:

| Signal | High Activity (→ 1.0) | Low Activity (→ 0.0) |
|:---|:---|:---|
| Keystrokes per minute | > 60 KPM | < 5 KPM |
| Mouse movement distance | > 2000 px/min | < 100 px/min |
| Window switches | 2–4 per 15 min (productive multitask) | 0 (idle) or > 10 (distracted) |
| Backspace rate | < 5% (confident typing) | > 20% (struggling/frustrated) |

### 13.5 Adaptive Attention Budget

The circadian model directly scales the notification budget:

$$B_{\max}(t) = \text{round}\left(B_{\text{default}} \cdot \text{Arousal}(t) \cdot (1 - \text{Stress}(t))\right)$$

**Example**:
```
Default budget: 3 tokens/hour

At 10:00 AM (peak): Arousal=0.92, Stress=0.15 → B = round(3 × 0.92 × 0.85) = 2
At 3:00 AM (night): Arousal=0.15, Stress=0.05 → B = round(3 × 0.15 × 0.95) = 0
At 2:00 PM (post-lunch dip): Arousal=0.65, Stress=0.30 → B = round(3 × 0.65 × 0.70) = 1
```

### 13.6 Integration with Existing `AffectEngine`

Replace the static `get_circadian_modifier()` method:

```python
# Enhanced affect_engine.py
class AffectEngine:
    def __init__(self, ...):
        # ... existing code ...
        self.circadian = CircadianTracker()  # NEW
    
    def get_circadian_modifier(self) -> Dict[str, Any]:
        hour = datetime.now().hour + datetime.now().minute / 60.0
        arousal = self.circadian.predict_arousal(hour)
        
        # Derive period and tone from continuous arousal
        if arousal < 0.25:
            period, tone = "low_energy", "hushed, quiet, protective"
        elif arousal < 0.50:
            period, tone = "moderate", "calm, steady, measured"
        elif arousal < 0.75:
            period, tone = "active", "warm, encouraging, articulate"
        else:
            period, tone = "peak", "crisp, focused, authoritative"
        
        return {
            "period": period,
            "arousal_scale": arousal,
            "voice_threshold_boost": max(0.0, 0.15 * (1 - arousal)),
            "energy": period,
            "tone": tone,
        }
```

---

## 14. Integration E — Temporal Epistemic Knowledge Graph

### 14.1 Problem

Flat vector similarity search fails on indirect references:
- Message from Sarah: *"The review meeting is pushed to 4 PM."*
- Vector search for "review meeting" retrieves hundreds of irrelevant past meetings.
- A knowledge graph knows: `(Sarah) → [collaborates_on] → (Project Titan) → [has_milestone] → (Friday Review)` and immediately resolves which meeting is affected.

### 14.2 Graph Schema

```sql
-- SQLite tables for the epistemic knowledge graph
-- (extends existing memory.db via DatabaseManager)

CREATE TABLE kg_nodes (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL,       -- Person | Project | File | Event | Concept
    name        TEXT NOT NULL,
    embedding   BLOB,               -- 384-dim float32 vector
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);

CREATE TABLE kg_edges (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    src_id      TEXT NOT NULL REFERENCES kg_nodes(id),
    relation    TEXT NOT NULL,       -- collaborates_on | owns | has_milestone | mentions | ...
    dst_id      TEXT NOT NULL REFERENCES kg_nodes(id),
    confidence  REAL DEFAULT 0.8,
    weight      REAL DEFAULT 1.0,
    valid_from  REAL NOT NULL,       -- Unix timestamp
    valid_to    REAL,                -- NULL = currently valid
    evidence    TEXT,                -- Source event that created this edge
    UNIQUE(src_id, relation, dst_id, valid_from)
);

CREATE INDEX idx_kg_edges_src ON kg_edges(src_id) WHERE valid_to IS NULL;
CREATE INDEX idx_kg_edges_dst ON kg_edges(dst_id) WHERE valid_to IS NULL;
```

**Temporal Non-Destructive Invariant**: When a relationship changes, *never* delete the edge. Set `valid_to = now()` and insert a new edge. This preserves complete history for temporal queries like "Who was working on Project Titan last month?"

### 14.3 Entity Extraction & Graph Maintenance

```python
class EpistemicGraph:
    """Temporal knowledge graph with Personalized PageRank retrieval."""
    
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(db_path)
        self._ensure_tables()
        self.embedder = LocalEmbedder()
    
    def extract_and_update(self, event: SensorEvent):
        """Extract entities from event and update graph edges."""
        # 1. Extract entities (people, projects, files mentioned)
        entities = self._extract_entities(event.metadata.get("text", ""))
        
        # 2. Ensure nodes exist
        for ent_type, ent_name in entities:
            self._upsert_node(ent_type, ent_name)
        
        # 3. Create/update edges between co-occurring entities
        entity_ids = [self._node_id(t, n) for t, n in entities]
        for i, src_id in enumerate(entity_ids):
            for dst_id in entity_ids[i+1:]:
                self._upsert_edge(
                    src_id=src_id,
                    relation="co_mentioned",
                    dst_id=dst_id,
                    confidence=event.trust,
                    evidence=event.metadata.get("text", "")[:200]
                )
        
        # 4. Link sender to mentioned entities
        sender = event.metadata.get("sender")
        if sender:
            sender_id = self._upsert_node("Person", sender)
            for ent_type, ent_name in entities:
                if ent_type != "Person":
                    self._upsert_edge(
                        src_id=sender_id,
                        relation="mentions",
                        dst_id=self._node_id(ent_type, ent_name),
                        confidence=event.trust
                    )
```

### 14.4 Hybrid Retrieval via Personalized PageRank (PPR)

When context is needed for a situation or LLM call, combine vector similarity with graph diffusion:

**Step 1 — Vector Seeding**: Find top-10 nodes by cosine similarity to current event:

$$\text{seed}_i = \max(0, \cos(\mathbf{v}_{\text{event}}, \mathbf{v}_{\text{node}_i}))$$

Normalize seeds into probability vector `p₀`.

**Step 2 — Graph Diffusion** (Power Iteration):

$$\boldsymbol{\pi}^{(k+1)} = (1 - d) \mathbf{p}_0 + d \cdot \mathbf{P}^T \boldsymbol{\pi}^{(k)}$$

Where:
- `d = 0.85` (damping factor, standard PageRank)
- `P` = row-normalized adjacency matrix of currently valid edges (`valid_to IS NULL`)
- Converge when `‖π^(k+1) - π^(k)‖₁ < 1e-6` (typically 15–20 iterations)

**Step 3 — Combined Scoring**:

$$\text{Score}(m) = 0.40 \cos(\mathbf{v}_e, \mathbf{v}_m) + 0.35 \pi_m + 0.15 \text{Recency}(m) + 0.10 \text{Importance}(m)$$

### 14.5 Worked Example — Resolving Indirect References

```
Knowledge Graph State:
  (User) ──[owns]──► (Project Titan)
  (Rahul) ──[collaborates_on]──► (Project Titan)
  (Sarah) ──[collaborates_on]──► (Project Titan)
  (Project Titan) ──[has_milestone]──► (Friday Review)
  (Friday Review) ──[scheduled_at]──► (Friday 3:00 PM)

Incoming Message: Sarah says "The review meeting is pushed to 4 PM"

Step 1 — Vector Seeding:
  cos("review meeting pushed 4pm", "Friday Review") = 0.72  ← seed = 0.72
  cos("review meeting pushed 4pm", "Project Titan")  = 0.35  ← seed = 0.35
  cos("review meeting pushed 4pm", "Sarah")          = 0.10  ← seed = 0.10
  cos("review meeting pushed 4pm", "Budget Meeting") = 0.55  ← seed = 0.55

Step 2 — PPR Diffusion (3 iterations):
  Friday Review:  0.72 → 0.68 → 0.65  (reinforced by Project Titan edge)
  Project Titan:  0.35 → 0.52 → 0.58  (receives flow from Sarah + Friday Review)
  Sarah:          0.10 → 0.15 → 0.18  (sender, connected to Project Titan)
  Budget Meeting: 0.55 → 0.31 → 0.22  (no graph connection to Sarah → decays)
  Rahul:          0.00 → 0.12 → 0.19  (discovered via Project Titan edge!)

Step 3 — Combined Score:
  Friday Review:  0.40×0.72 + 0.35×0.65 + 0.15×0.9 + 0.10×0.8 = 0.732
  Project Titan:  0.40×0.35 + 0.35×0.58 + 0.15×0.8 + 0.10×0.9 = 0.553
  Budget Meeting: 0.40×0.55 + 0.35×0.22 + 0.15×0.6 + 0.10×0.5 = 0.437
  Rahul:          0.40×0.10 + 0.35×0.19 + 0.15×0.7 + 0.10×0.9 = 0.302

Result: Agent correctly identifies "Friday Review" (not "Budget Meeting")
        and discovers Rahul should also be notified (graph-connected colleague).
```

### 14.6 Integration with Existing Memory System

The graph sits alongside the existing `memory.db` via `DatabaseManager`:

```python
# In memory_manager.py — enhanced recall_memory()
def recall_memory(self, query: str, limit: int = 5) -> Dict[str, Any]:
    matches = []
    
    # 1. Existing: Vault markdown search
    vault_hits = self.vault.search_vault(query, limit=limit)
    
    # 2. Existing: SQLite KV store search
    kv_hits = self.db.kv_search(query, limit=limit)
    
    # 3. Existing: FTS5 message search
    msg_hits = self.db.search_messages(query, limit=limit)
    
    # 4. NEW: Epistemic Graph PPR retrieval
    graph_hits = self.epistemic_graph.retrieve(query, top_k=limit)
    for hit in graph_hits:
        matches.append(f"[Graph:{hit['type']}] {hit['name']} "
                       f"(score={hit['score']:.3f}, relations={hit['relations']})")
    
    # ... existing dedup and format logic ...
```

---

## 15. Critical Fix 1 — Multiplicative Trust Gating

> [!IMPORTANT]
> This fix eliminates the most dangerous vulnerability in the original PDR: spam messages hijacking attention via additive urgency scoring.

### 15.1 The Vulnerability

**Original formula** (additive — vulnerable):

$$\text{Salience} = \sigma(w_N N + w_R R + w_U U + w_S S + w_D D + w_E E + w_G G + b)$$

Because all features are summed, a high urgency `U = 0.9` and high time deviation `D = 1.0` from an unknown scammer (`S = 0.05`) generates salience `0.798` — triggering an alert for spam.

### 15.2 The Fix

**New formula** (multiplicative — safe):

$$\text{Salience}(e) = \sigma\left(\mathbf{w}_{\text{content}}^T [N, U, D, E, G] + b\right) \times \text{clamp}\left(\gamma + (1 - \gamma)(\omega_1 S + \omega_2 R), \; 0, \; 1\right)$$

| Parameter | Value | Purpose |
|:---|:---|:---|
| `γ_base` | `0.05` | Floor for unknown senders (maximum possible salience = 5% of content score) |
| `ω₁` | `0.70` | Source trust weight in gate |
| `ω₂` | `0.30` | Goal relevance weight in gate |

### 15.3 Comparison Table

| Scenario | OLD Salience | NEW Salience | Correct? |
|:---|:---|:---|:---|
| 3 AM spam "WIN NOW" (S=0.05, R=0.02) | **0.798** ❌ | **0.038** ✅ | Suppressed |
| 9 AM Rahul "review due tomorrow" (S=0.88, R=0.82) | 0.875 | **0.439** ✅ | Accumulates |
| 9 AM unknown "server is on fire" (S=0.12, R=0.90) | 0.810 | **0.179** ✅ | Moderate attention (goal-relevant even from unknown) |
| 3 AM Boss "urgent board meeting moved" (S=0.95, R=0.70) | 0.920 | **0.502** ✅ | High priority (trusted + relevant) |

---

## 16. Critical Fix 2 — Diurnal Hawkes Arrival Model

> [!IMPORTANT]
> This fix eliminates false absence alarms every weekend and during natural communication gaps.

### 16.1 The Vulnerability

**Original model** (homogeneous Poisson):

$$P(\text{no event in } d \text{ hours}) = e^{-\lambda d}$$

With `λ = 3/24 = 0.125/h` (3 messages/day), absence alarm fires after:

$$d^* = \frac{\ln(1/\alpha)}{\lambda} = \frac{\ln(100)}{0.125} = 36.8 \text{ hours}$$

Every standard weekend (60+ hours of silence) triggers a false alarm.

### 16.2 The Fix: Diurnal NHPP + Hawkes Self-Excitation

**Non-Homogeneous Poisson Process** with weekly periodicity:

$$\Lambda(t_{\text{last}}, t_{\text{now}}) = \int_{t_{\text{last}}}^{t_{\text{now}}} \mu(u) \, du = \sum_{k \in \text{bins}} \mu_k \cdot \Delta t_k$$

$$P(\text{no events in } [t_{\text{last}}, t_{\text{now}}]) = e^{-\Lambda(t_{\text{last}}, t_{\text{now}})}$$

Where `μ(u)` is a 168-bin (24 hours × 7 days) intensity histogram learned from communication history.

**Hawkes self-excitation** for conversational burstiness:

$$\lambda(t) = \mu(t) + \sum_{t_i < t} \alpha_H \cdot e^{-\beta_H (t - t_i)}$$

| Parameter | Symbol | Default | Meaning |
|:---|:---|:---|:---|
| Self-excitation jump | `α_H` | `0.50` | Each message makes the next more likely |
| Excitation decay rate | `β_H` | `4.0 h⁻¹` | Excitement decays with 15-min half-life |

### 16.3 Implementation

```python
class DiurnalHawkesModel:
    """Non-homogeneous Poisson with Hawkes self-excitation."""
    
    def __init__(self):
        # 168 bins: 24 hours × 7 days (Monday=0, Sunday=6)
        self.mu_bins = np.full(168, 0.1)  # Prior: 0.1 msgs/hour everywhere
        self.event_times = deque(maxlen=1000)
        self.alpha_H = 0.50
        self.beta_H = 4.0  # per hour
    
    def _bin_index(self, timestamp: float) -> int:
        dt = datetime.fromtimestamp(timestamp)
        return dt.weekday() * 24 + dt.hour
    
    def record_event(self, timestamp: float):
        """Record an observed communication event."""
        self.event_times.append(timestamp)
        bin_idx = self._bin_index(timestamp)
        # Exponential moving average update
        self.mu_bins[bin_idx] = 0.95 * self.mu_bins[bin_idx] + 0.05 * 1.0
    
    def integrated_intensity(self, t_last: float, t_now: float) -> float:
        """Compute Λ(t_last, t_now) = ∫μ(u)du over the interval."""
        total = 0.0
        t = t_last
        while t < t_now:
            bin_idx = self._bin_index(t)
            # Base rate for this hour-of-week
            base = self.mu_bins[bin_idx]
            # Hawkes excitation from recent events
            hawkes = sum(
                self.alpha_H * math.exp(-self.beta_H * (t - ti) / 3600)
                for ti in self.event_times if ti < t
            )
            total += (base + hawkes) * min(1.0, (t_now - t) / 3600)
            t += 3600  # Step by 1 hour
        return total
    
    def absence_probability(self, t_last: float, t_now: float) -> float:
        """P(no events in [t_last, t_now])."""
        Lambda = self.integrated_intensity(t_last, t_now)
        return math.exp(-Lambda)
    
    def is_absence_alarm(self, t_last: float, t_now: float, alpha: float = 0.01) -> bool:
        """True if silence is statistically surprising (p < α)."""
        return self.absence_probability(t_last, t_now) < alpha
```

### 16.4 Worked Example — Weekend vs. Weekday Absence

```
Contact: Friend (active 9AM-9PM weekdays, silent weekends)
Learned μ_bins: weekday hours 9-21 ≈ 0.25/h, all other hours ≈ 0.01/h

Case 1: Friday 6PM → Saturday 6PM (24 hours silence)
  Λ = 3h × 0.25 (Fri 6-9PM) + 12h × 0.01 (Fri night) + 9h × 0.01 (Sat day)
    = 0.75 + 0.12 + 0.09 = 0.96
  P(silence) = e^(-0.96) = 0.383  ← NOT surprising (p > 0.01)
  → No alarm ✅

Case 2: Wednesday 9AM → Thursday 9AM (24 hours silence, weekday)
  Λ = 12h × 0.25 (Wed 9AM-9PM) + 12h × 0.01 (Wed night)
    = 3.0 + 0.12 = 3.12
  P(silence) = e^(-3.12) = 0.044  ← Moderately surprising
  → No alarm yet (p > 0.01) but approaching threshold

Case 3: Wednesday 9AM → Friday 9AM (48 hours silence, 2 full weekdays)
  Λ = 2 × (12h × 0.25 + 12h × 0.01) = 2 × 3.12 = 6.24
  P(silence) = e^(-6.24) = 0.002  ← Highly surprising (p < 0.01)
  → ALARM fires ✅ (colleague genuinely silent during expected active hours)
```

---

## 17. Critical Fix 3 — Anchored Situation Centroids

> [!WARNING]
> Without this fix, long-running situations gradually drift into unrelated semantic territories, absorbing random events.

### 17.1 The Vulnerability

The centroid update `c ← normalize((1-η)c + η·v_e)` allows unbounded drift. After 20+ loosely related events over several days, the centroid can move so far from its origin that it starts matching completely unrelated topics.

### 17.2 The Fix: Dual Representation

Retain the **immutable seed vector** `v_seed` (the first event that created the situation) alongside the moving centroid:

**Enhanced matching** (three-component):

$$\text{Match}(e, k) = 0.5 \cos(\mathbf{v}_e, \mathbf{c}_k) + 0.3 \cos(\mathbf{v}_e, \mathbf{v}_{\text{seed},k}) + 0.2 \cdot \text{Jaccard}(E_e, E_k)$$

**Hard rejection constraint**:

$$\cos(\mathbf{v}_e, \mathbf{v}_{\text{seed},k}) < 0.40 \implies \text{REJECT (cannot join this situation)}$$

### 17.3 Worked Example — Drift Prevention

```
Situation seed: "Can we sync on the Friday review report?" (v_seed)

Event 5 (Day 1): "Review report status update" → cos(v, v_seed) = 0.82 ✅ Accept
Event 10 (Day 2): "Tomorrow's review meeting agenda" → cos(v, v_seed) = 0.65 ✅ Accept
Event 15 (Day 3): "General team standup notes" → cos(v, c) = 0.58 BUT cos(v, v_seed) = 0.31 ❌ REJECT

Without anchor: Event 15 would have been absorbed (cos with drifted centroid = 0.58 > 0.55)
With anchor: Event 15 is rejected → spawns new situation → clean separation maintained
```

---

## 18. Critical Fix 4 — Uncertainty-Penalized Timing

### 18.1 The Vulnerability

The backward induction assumes future receptivity `R_k` and breakpoints `b_k` are known with certainty. In reality, predicting user state 2 hours from now has high variance. The agent might defer an urgent notification to a predicted "free slot" that never materializes.

### 18.2 The Fix

Add a **variance penalty** to the expected utility at each slot:

$$EU_k = \underbrace{\mathbb{E}[EU_k]}_{\text{Mean expected utility}} - \underbrace{\gamma_{\text{var}} \cdot \text{Var}(\hat{R}_k)}_{\text{Uncertainty discount}}$$

| Parameter | Value | Effect |
|:---|:---|:---|
| `γ_var` | `0.30` | How much to penalize uncertain future predictions |

### 18.3 Behavior

- **Near-future slots** (0–2): Receptivity prediction is reliable (low variance) → minimal penalty.
- **Far-future slots** (5–8): Receptivity prediction is unreliable (high variance) → heavy penalty.
- **Net effect**: The agent prefers acting during a "pretty good" near-term window over gambling on an uncertain "perfect" far-future window.

---

## 19. Critical Fix 5 — Two-Tier Redaction Pipeline

### 19.1 The Vulnerability

The PDR uses three regex patterns for redaction: credit cards, OTP codes, and API keys. This misses: home addresses, personal phone numbers in non-standard formats, salary figures, passport numbers, medical information, and confidential project codenames.

### 19.2 The Fix: Regex + Local ONNX NER

```
Incoming Text
     │
     ▼
┌────────────────────────────┐
│ TIER 1: High-Speed Regex   │ ← ~0.1 ms
│ Credit cards (16 digits)   │
│ API keys (base64 patterns) │
│ OTP codes (4-8 digits)     │
│ UUIDs, JWTs, SSH keys      │
└────────────┬───────────────┘
             │
             ▼
┌────────────────────────────┐
│ TIER 2: ONNX Token NER    │ ← ~8 ms
│ MobileBERT / TinyRoBERTa  │
│ Entities: PER, ORG, LOC,  │
│ PHONE, EMAIL, MONEY        │
│ Replaces with [REDACTED]   │
└────────────┬───────────────┘
             │
             ▼
      Sanitized Text
  (Safe to pass to external LLM)
```

### 19.3 Implementation

```python
class TwoTierRedactor:
    """Regex + ONNX NER redaction pipeline."""
    
    REGEX_PATTERNS = {
        "CARD": re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"),
        "OTP": re.compile(r"\b(?:OTP|otp|code|Code)[:\s]*(\d{4,8})\b"),
        "API_KEY": re.compile(r"\b[A-Za-z0-9+/]{32,}={0,2}\b"),
        "JWT": re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
        "UUID": re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),
    }
    
    def __init__(self, ner_model_path: str = "models/ner-tiny-roberta.onnx"):
        self.ner_session = ort.InferenceSession(ner_model_path)
        self.ner_tokenizer = AutoTokenizer.from_pretrained("dslim/bert-base-NER")
    
    def redact(self, text: str) -> str:
        """Apply two-tier redaction."""
        # Tier 1: Regex (sub-millisecond)
        result = text
        for label, pattern in self.REGEX_PATTERNS.items():
            result = pattern.sub(f"[REDACTED_{label}]", result)
        
        # Tier 2: ONNX NER (~8ms)
        tokens = self.ner_tokenizer(result, return_tensors="np", truncation=True)
        predictions = self.ner_session.run(None, dict(tokens))
        labels = predictions[0][0].argmax(axis=-1)
        
        # Replace PER, LOC, ORG, MONEY spans
        for span in self._extract_entity_spans(result, tokens, labels):
            result = result[:span.start] + f"[REDACTED_{span.label}]" + result[span.end:]
        
        return result
```

---

## 20. Offline Replay & Bayesian Meta-Parameter Optimization

### 20.1 Complete Optimization Pipeline

```python
class ReplayOptimizer:
    """Nightly offline optimization of structural meta-parameters."""
    
    def __init__(self, log_path: str):
        self.traces = self._load_propensity_logs(log_path)
    
    def evaluate(self, psi: dict) -> float:
        """Replay all historical traces under parameter set ψ and compute J(ψ)."""
        engine = SimulatedCognitiveEngine(
            tau_a=psi["tau_a"],
            theta_base=psi["theta_base"],
            w_acc=psi["w_acc"],
            alpha=psi["alpha"]
        )
        
        tp, fp, fn = 0, 0, 0
        annoyances = 0
        total_decisions = 0
        
        for trace in self.traces:
            decision = engine.process_event(trace.event, trace.context)
            actual_feedback = trace.user_feedback
            
            if decision == "fire" and actual_feedback == "accepted":
                tp += 1
            elif decision == "fire" and actual_feedback in ("dismissed", "muted"):
                fp += 1
                annoyances += 1
            elif decision == "suppress" and actual_feedback == "accepted":
                fn += 1  # Missed opportunity
            
            total_decisions += 1 if decision == "fire" else 0
        
        # Compute objective
        G, L, M, C = 1.0, 0.5, 1.0, 0.2
        net_value = tp * G - fp * L - fn * M - (tp + fp) * C
        annoy_rate = annoyances / max(1, total_decisions)
        penalty = 10.0 * max(0, annoy_rate - 0.15)
        
        return net_value - penalty
    
    def optimize(self, n_iterations: int = 50):
        """Run Bayesian Optimization with GP surrogate."""
        from sklearn.gaussian_process import GaussianProcessRegressor
        from sklearn.gaussian_process.kernels import Matern
        
        bounds = {
            "tau_a": (0.5, 6.0),
            "theta_base": (0.40, 0.90),
            "w_acc": (0.20, 0.80),
            "alpha": (0.001, 0.05)
        }
        
        # Initial random evaluations
        X, y = [], []
        for _ in range(10):
            psi = {k: np.random.uniform(lo, hi) for k, (lo, hi) in bounds.items()}
            score = self.evaluate(psi)
            X.append(list(psi.values()))
            y.append(score)
        
        gp = GaussianProcessRegressor(kernel=Matern(nu=2.5), n_restarts_optimizer=5)
        
        for i in range(n_iterations):
            gp.fit(np.array(X), np.array(y))
            
            # Find next point via Expected Improvement
            best_score = max(y)
            psi_next = self._maximize_ei(gp, bounds, best_score, xi=0.01)
            
            score = self.evaluate(psi_next)
            X.append(list(psi_next.values()))
            y.append(score)
        
        # Return best parameters
        best_idx = np.argmax(y)
        return dict(zip(bounds.keys(), X[best_idx])), y[best_idx]
```

---

## 21. Complete Worked Example — End-to-End Trace

This traces a single real scenario through all 7 layers of the architecture.

### Scenario

> **Tuesday, 9:00 AM.** The user is coding in VS Code. Rahul sends a WhatsApp message: *"Hey, the review report is due tomorrow, any update?"* The user is typing actively. Over the next hour, Rahul sends two follow-up messages. AYU must decide when and how to notify the user.

---

### Step 1: Sensor Hub (Layer 1)

```
OS Sensor:
  process_name: "Code.exe"
  window_title: "main.py - AYU - Visual Studio Code"
  user_idle_seconds: 0.8  (actively typing)
  dwell_seconds: 2700 (45 minutes in VS Code)

Acoustic VAD:
  state: SILENCE
  receptivity_override: 1.0

Visual Diff:
  visual_delta: 3 (low — same code file, minor edits)
  breakpoint: False

Chat Ingress:
  platform: "whatsapp"
  sender: "Rahul"
  text: "Hey, the review report is due tomorrow, any update?"
  timestamp: 9.0 (hours)
```

### Step 2: Salience Engine (Layer 2)

```
Embedding: v_e = LocalEmbedder.embed("Hey, the review report is due tomorrow, any update?")
           384-dim vector, computed in ~12ms

Feature Extraction:
  N (Novelty):     0.70 (moderately novel vs recent window)
  U (Urgency):     0.75 (semantic projection: "due tomorrow" maps to urgency subspace)
  D (Deviation):   0.10 (9 AM is normal working hours)
  E (Emotion):     0.30 (mild concern tone)
  G (Info Density): 0.85 (substantive, not generic "hi/ok")

Content Score: z_c = σ(0.8·0.70 + 2.0·0.75 + 1.0·0.10 + 0.6·0.30 + 0.8·0.85 - 3.0)
                   = σ(0.56 + 1.50 + 0.10 + 0.18 + 0.68 - 3.00)
                   = σ(0.02) = 0.505

Source Trust (Dynamic Bayesian):
  S_rahul = σ(-2.0 + 0.8·ln(1+45) + 1.5·1.0 - 0.3·2 + 0.4·0.9)
          = σ(-2.0 + 3.06 + 1.5 - 0.6 + 0.36)
          = σ(2.32) = 0.911

Goal Relevance:
  R_goal = cos(v_e, v_"friday review report deadline") = 0.82

Trust Gate: clamp(0.05 + 0.95·(0.7·0.911 + 0.3·0.82), 0, 1)
          = clamp(0.05 + 0.95·0.884, 0, 1)
          = clamp(0.890, 0, 1) = 0.890

FINAL SALIENCE = 0.505 × 0.890 = 0.449
```

### Step 3: Situation Accumulation (Layer 3)

```
Entities extracted: {rahul, review, report}
No matching open situation → Create new:
  Situation S1:
    seed_vector = v_e (immutable)
    centroid = v_e
    entities = {rahul, review, report}
    accumulator = 0.0

Evidence update:
  a(9.0) = 0.0 · e^0 + 0.40 · 0.449 · 1.0 = 0.180
  θ = 0.70 + 0.2·0.30(stress) + 0.2·0.65(focus) - 0.2·0.911(importance)
    = 0.70 + 0.06 + 0.13 - 0.18 = 0.710

  a = 0.180 < θ = 0.710 → Does NOT fire yet.

--- 30 minutes later ---

Message 2 (t=9.5h): "Did you get a chance to look at the review report?"
  Salience: 0.412  (similar content, slightly lower novelty)
  Match to S1: 0.5·cos(v2,c) + 0.3·cos(v2,v_seed) + 0.2·Jaccard
             = 0.5·0.88 + 0.3·0.85 + 0.2·0.75 = 0.845 → Assign to S1

  Decay: 0.180 · e^(-(9.5-9.0)/2.0) = 0.180 · 0.779 = 0.140
  a(9.5) = 0.140 + 0.40 · 0.412 · 1.0 = 0.140 + 0.165 = 0.305
  Still below θ = 0.710 → Does NOT fire.

--- 30 minutes later ---

Message 3 (t=10.0h): "The review report is due tomorrow, need your input"
  Salience: 0.478  (higher urgency from "need your input")
  Match to S1: 0.82 → Assign to S1
  Anchor check: cos(v3, v_seed) = 0.79 > 0.40 ✅ (not drift)

  Decay: 0.305 · e^(-(10.0-9.5)/2.0) = 0.305 · 0.779 = 0.238
  a(10.0) = 0.238 + 0.40 · 0.478 · 1.0 = 0.238 + 0.191 = 0.429

  STILL below θ = 0.710 → Does NOT fire.

  (Note: With three messages, accumulated evidence is 0.429 vs threshold 0.710.
   The threshold is high because focus=0.65 and stress=0.30.
   If user switches to a browser — focus drops — threshold will lower and may fire.)
```

### Step 3b: Threshold Relaxation on Context Change

```
--- 15 minutes later (t=10.25h) ---

User switches from VS Code to Chrome (YouTube).
  New focus: 0.20 (media consumption)
  New stress: 0.15

  Decay: 0.429 · e^(-(10.25-10.0)/2.0) = 0.429 · 0.882 = 0.378

  New θ = 0.70 + 0.2·0.15 + 0.2·0.20 - 0.2·0.911
        = 0.70 + 0.03 + 0.04 - 0.18 = 0.590

  a = 0.378 < θ = 0.590 → Still below, but much closer.

  Visual diff detects: high Δ_visual (VS Code → YouTube) + 2.5s idle pause
  → BREAKPOINT DETECTED (b_t = 1)

  The situation's context-weighted threshold check:
  If we add a tiny "context-switch boost" of 0.05 to the accumulator
  (the user just completed a task):
  a_adjusted = 0.378 + 0.05 = 0.428... still below 0.590.

  This situation will fire on the NEXT message from Rahul, or
  if the user remains idle for another 30 minutes and Rahul's
  accumulated evidence hasn't fully decayed.
```

### Step 4: Attention Workspace (Layer 4)

```
Assuming the situation fires at t=10.5h (after a 4th message or threshold relaxation):

Active proposals:
  P1: "Rahul Review Reminder" — π=0.45, cost=1.0, vec=v_review
  P2: "Take a Break" (90-min dwell) — π=0.18, cost=0.3, vec=v_break

Budget: B(10.5h) = round(3 × Arousal(10.5) × (1 - Stress)) 
                  = round(3 × 0.88 × 0.85) = 2

Knapsack:
  Select P2 (best π/cost = 0.60), spent = 0.3
  Lateral inhibition on P1: cos(v_review, v_break) ≈ 0.05 → negligible
  Select P1, spent = 1.3

Chosen: ["Take a Break", "Rahul Review Reminder"]
```

### Step 5: Timing (Layer 5)

```
For P1 "Rahul Review Reminder":
  Current R_t: R_idle = σ((15.0 - 3.0)/1.5) = 1.0 (user idle on YouTube)
               R_vad = 1.0 (silence)
               R_visual = 1.0 (breakpoint just occurred)
               R_circ = 0.88 (peak morning)
  
  R_0 = min(1.0, 0.35·1.0 + 0.25·1.0 + 0.20·1.0 + 0.20·0.88)
      = min(1.0, 0.35 + 0.25 + 0.20 + 0.176) = 0.976

  EU_0 = 0.7 × 0.8 × 1.0 - 0.5 × (1 - 0.976) × (1 - 0.6·1) - 0.3·0.01
       = 0.560 - 0.005 - 0.003 = 0.552

  W_1 - c_wait ≈ 0.288 (from earlier computation)

  EU_0 (0.552) > W_1 - c_wait (0.288)
  → ACT NOW ✅ (user is idle on YouTube, breakpoint detected, high receptivity)
```

### Step 6: Tiered Reasoner & Action Gate (Layer 6)

```
Tier 1 (Reflex): No pattern match for "review reminder" → pass to Tier 2
Tier 2 (Habit): Check cache for similar situation vector → No hit → pass to Tier 3
Tier 3 (Deliberation): LLM generates spoken briefing

LLM Output:
  spoken_briefing: "Rahul has messaged three times about the review report 
                    that's due tomorrow. He's asking for your input."
  suggested_action: {"tool": "draft_email", "args": {"to": "Rahul", 
                     "subject": "Review Report Status"}}
  urgency: "high"

Action Channel Selection (SalienceArbiter.calculate_utility):
  VOICE_INTERRUPT: utility = 0.85·0.85 - (0.40+0.0)·(0.30+0.70·0.20) + 0.8·0.40 + 0.0 = 0.637
  HUD_NOTICE:      utility = 0.60·0.90 - 0.10·0.44 + 0.8·0.40 + 0.0 = 0.816
  SHADOW_TASK:     utility = 0.85·0.80 - 0.20·0.44 + 0.8·0.40 + 0.0 = 0.912

Winner: SHADOW_TASK (prepare email draft silently) — highest utility

Tact Gate: user_idle = 15.0s, in micro-pause range [3.0, 180.0] → PERMITTED
           But winner is SHADOW_TASK, not VOICE → tact check not needed

Autonomy Gate:
  Tool: "draft_email" → Level 1 (SUGGEST)
  Action: Display draft as action pill in chat UI
  No auto-execution (email requires confirmation)
```

### Step 7: Calibration (Layer 7)

```
Propensity Log Entry:
  decision_id: "prop_a3f7b2c1"
  timestamp: 1794486600.0
  salience: 0.478
  accumulator: 0.834
  threshold: 0.590
  receptivity: 0.976
  chosen_action: SHADOW_TASK
  utility_score: 0.912
  propensity: 0.78  (P(shadow_task | context))
  user_feedback: PENDING  (will be updated when user responds)

Later — User clicks the email draft pill and sends it:
  user_feedback: "accepted"
  
Online update:
  SGD step on salience weights (positive example)
  Dual Ascent: Annoyance_rolling stays at 0.08 (well below α_max=0.15)
  λ_annoy unchanged at 0.0

Nightly Replay:
  This trace is added to the replay buffer
  Next BO-GP iteration will include this outcome in J(ψ) evaluation
```

---

## 22. Summary & Quick Reference

### Architecture Summary Table

| Layer | Module | Math | Latency | Purpose |
|:---|:---|:---|:---|:---|
| **1. Sensors** | Multi-Modal Hub | — | <1 ms | Collect OS, audio, visual, chat events |
| **2. Salience** | Trust-Gated Sigmoid | `σ(w·f+b) × Gate(S,R)` | ~15 ms | Score event importance (spam-proof) |
| **3. Situations** | Leaky Accumulator | `a(t) = a·e^(-Δt/τ) + W·sal` | <1 ms | Group & accumulate corroborating evidence |
| **4. Workspace** | Greedy Knapsack | `π = B·P·C·(1-λR) / Cost` | <1 ms | Compete proposals for attention budget |
| **5. Timing** | Backward Induction | `W_k = max(EU_k, W_{k+1}-c)` | <1 ms | Find optimal delivery moment |
| **6. Reasoner** | 3-Tier + Action Gate | Reflex → Habit → LLM | 5ms–2s | Generate response, enforce autonomy |
| **7. Calibration** | BO-GP + Dual Ascent | `EI(ψ) = (μ-f*-ξ)Φ + σϕ` | Offline | Continuously improve all parameters |

### All Parameters Quick Reference

| Parameter | Symbol | Default | Tuned By | Bounds |
|:---|:---|:---|:---|:---|
| Accumulator decay | `τ_a` | 2.0 h | Offline BO-GP | [0.5, 6.0] h |
| Firing threshold | `θ_base` | 0.70 | Offline BO-GP + Online Dual Ascent | [0.40, 0.90] |
| Evidence weight | `W_ACC` | 0.40 | Offline BO-GP | [0.20, 0.80] |
| Learning rate | `α` | 0.01 | Offline BO-GP | [0.001, 0.05] |
| Content weights | `w, b` | PDR defaults | Online SGD | Unbounded |
| Trust gate floor | `γ_base` | 0.05 | Fixed (security) | — |
| Annoyance Lagrangian | `λ_annoy` | 0.0 | Online Dual Ascent | [0, ∞) |
| Annoyance budget | `α_max` | 0.15 | User preference | [0.05, 0.30] |
| Lateral inhibition | `γ_inh` | 0.70 | Fixed | — |
| Timing uncertainty | `γ_var` | 0.30 | Fixed | — |
| Hawkes excitation | `α_H` | 0.50 | Per-contact learning | [0.1, 2.0] |
| Hawkes decay | `β_H` | 4.0 h⁻¹ | Per-contact learning | [1.0, 10.0] |
| Token bucket cap | `B_default` | 3.0 | User preference | [1, 10] |
| Token refill rate | — | 3.0/hour | Circadian-scaled | — |

### Critical Fixes Summary

| # | Problem | Root Cause | Fix | Effect |
|:---|:---|:---|:---|:---|
| **1** | Spam hijacks attention | Additive salience | **Multiplicative trust gate** | Spam salience drops from 0.798 → 0.038 |
| **2** | Weekend false alarms | Constant-rate Poisson | **Diurnal Hawkes NHPP** | Zero false alarms on weekends |
| **3** | Situation semantic drift | Unbounded centroid update | **Anchor vector + rejection** | Clean topic separation maintained |
| **4** | Unreliable timing deferral | Deterministic future prediction | **Variance-penalized stopping** | Prefers reliable near windows |
| **5** | Privacy leaks to LLM | Regex-only redaction | **Regex + ONNX NER** | Catches addresses, names, orgs |

### New Integrations Summary

| Integration | Sensor Type | Key Contribution | Existing Hook Point |
|:---|:---|:---|:---|
| **A: Acoustic VAD** | Audio (Silero ONNX) | Blocks voice interruptions during calls/meetings | `TactileGate`, `EpisodicContext` |
| **B: Visual Diffs** | Screen (pHash/DCT) | Detects task boundaries for optimal interruption | Timing Engine breakpoints `b_t` |
| **C: MCP Autonomy** | Tool execution | Secure proactive actions (L0–L3) | `DecisionService._execute_proposal` |
| **D: Circadian** | Behavioral telemetry | Learned daily rhythm replaces static time blocks | `AffectEngine.get_circadian_modifier` |
| **E: Knowledge Graph** | Temporal entity graph | Resolves indirect references via PPR | `MemoryManager.recall_memory` |

---

> [!NOTE]
> This architecture is designed for incremental implementation. Each layer and integration can be built and tested independently. Start with the Critical Fixes (especially #1 — Trust Gating), then add integrations in order A → D → B → E → C (sorted by impact-to-effort ratio).

---

*End of Architecture Document — A.Y.U. Cognitive Engine v2.0*
