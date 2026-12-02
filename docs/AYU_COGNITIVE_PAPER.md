# A.Y.U. Brain Architecture (`src/brain/`): Mathematical Foundations of the 7-Layer Cognitive Cascade

> **Scope**: `src/brain/` (`cognitive/`, `awareness/`, `memory/`)
> **Reference Specs**: [`src/brain/cognitive/docs/architecture.md`](../src/brain/cognitive/docs/architecture.md) · [`v3_implementation_plan.md`](../src/brain/cognitive/docs/v3_implementation_plan.md)
> **Status**: Active Research & Engineering Specification

---

## Abstract

`src/brain/` implements A.Y.U.'s neuro-symbolic cognitive core as a **7-layer sensory-attention-deliberation cascade**. Instead of streaming raw OS events straight into an LLM (which causes high latency, API cost, and notification fatigue), incoming signals are filtered through sub-millisecond mathematical operations—reserving LLM inference strictly for promoted proposals. The architecture integrates: (1) isolated subprocess VAD & perceptual screen-diff breakpoint detection; (2) monotone trust-gated salience with Platt calibration and stakes-laundering bounds; (3) anchored situational evidence accumulation; (4) competitive attention workspace with submodular lateral inhibition; (5) uncertainty-penalized optimal stopping & Multi-Attribute Utility Arbitration (MAUA); (6) PAD affective homeostasis; (7) contextual LinUCB & Thompson Sampling bandits paired with Two-Way Dual-Ascent ("No Silence Collapse"); (8) Diurnal-Weekend Hawkes absence modeling with Benjamini-Hochberg FDR control; and (9) Hybrid Associative Memory retrieval (Episodic, Semantic, Epistemic Graph PPR, and MMR).

---

## 1. Layer 1 — Multi-Modal Sensory & Breakpoint Detection (`src/brain/cognitive/sensory/`)

### 1.1 Subprocess Silero VAD & WASAPI Coherence (`vad_worker.py`)
To isolate 30 ms Silero v5 ONNX inference from Python's GIL and SQLite threads, audio capture runs in a dedicated `multiprocessing.Process` on 512-sample chunks at $f_s = 16\text{ kHz}$, publishing receptivity to a shared atomic primitive `shared_receptivity`. Dual-channel WASAPI loopback coherence enforces multiplicative hard vetoes:

$$
R_{\text{voice}} =
\begin{cases}
0.0, & \text{speaker loopback has voice energy (active call/media)} \\
0.55, & \text{speaker silent and keyboard active (self-talk flow)} \\
1.0, & \text{otherwise}
\end{cases}
$$

### 1.2 Perceptual Screen Diffs (`screen_diff.py`)
Every $3.0\text{ s}$, a 64-bit DCT perceptual hash $\text{pH}_t$ is computed from desktop frames. A natural task breakpoint fires when visual context shifts while the operator pauses:

$$
\text{Breakpoint}(t) = \mathbb{I}\left[\text{Hamming}(\text{pH}_t, \text{pH}_{t-1}) \ge 12 \;\land\; 2.5\text{ s} \le t_{\text{idle}} \le 30.0\text{ s}\right]
$$

---

## 2. Layer 2 — Monotone Dual-Path Salience & Stakes-Laundering Guard (`attention/salience.py`)

`SalienceEngine.evaluate()` is a pure function enforcing four invariants:

1. **Monotonicity**: Increasing urgency, source trust $S$, or critical stakes can never reduce output salience.
2. **Additive Content + Bounded Multiplicative Trust Gate**:

$$
z_{\text{content}} = b + w_N N + w_U U_{\text{sem}} + w_D D_{\text{circ}} + w_E E + w_G G, \qquad \text{ContentProb} = \sigma(z_{\text{content}})
$$

$$
\text{Gate} = \text{clamp}\left(\gamma_{\text{base}} + (1 - \gamma_{\text{base}})\left(\omega_1 S + \omega_2 R_{\text{goal}} + \omega_3 \text{Stakes}_{\text{critical}}\right),\; \gamma_{\text{base}},\; 1.0\right)
$$

3. **Stakes-Laundering Guard**: Content-derived stakes from untrusted senders are hard-capped at $s_{\text{untrusted}} \le 0.84$, preventing external/prompt-injected messages from forcing open the critical attention lane.
4. **Platt-Calibrated Urgency**: Raw cosine similarity $x$ is mapped to calibrated probability via L2-regularized logistic regression ($\lambda_{\text{L2}} = 10^{-3}$):

$$
p(x) = \sigma(a x + b) = \frac{1}{1 + \exp(-(ax + b))}
$$

5. **Token-Bucketed Quarantine (`QuarantineGate`)**: Untrusted bursts are rate-limited by a continuous token bucket (capacity $= 2$, refill $= 1 / 4\text{ hr}$) and overflowed into a flagged digest—never silently dropped.

---

## 3. Layers 3 & 4 — Anchored Situations & Competitive Attention Workspace

### 3.1 Anchored Evidence Accumulation (`attention/situations.py`)
Situation accumulator $a_k(t)$ decays exponentially between events and matches incoming events $e$ against both the running centroid $c_k$ and the original seed vector $v_{\text{seed}}$:

$$
a_k(t) = a_k(t_{\text{prev}}) \exp\left(-\frac{t - t_{\text{prev}}}{\tau_a}\right) + W_{\text{acc}} \cdot \text{Sal}(e) \cdot \text{Trust}(e)
$$

$$
\text{Match}(e, k) = 0.5\cos(v_e, c_k) + 0.3\cos(v_e, v_{\text{seed}}) + 0.2\,\text{Jaccard}(E_e, E_k)
$$

An **Anchor Guard** rejects centroid drift if $\cos(v_e, v_{\text{seed}}) < 0.40$.

### 3.2 Attention Workspace & Lateral Inhibition (`arbitration/workspace.py`)
Proposals compete for a circadian-scaled attention budget $B(t)$ via priority-per-cost ratio $\pi_p$ and submodular lateral inhibition to suppress redundant notifications:

$$
\pi_p = \frac{\text{Benefit}_p \cdot P(\text{useful}_p) \cdot \text{Conf}_p \cdot (1 - \lambda_{\text{risk}} \cdot \text{Risk}_p)}{\text{Cost}_p}
$$

$$
\pi_j \leftarrow \pi_j \cdot \left(1 - \gamma_{\text{inh}} \cos(v_i, v_j)\right)
$$

---

## 4. Layer 5 — Optimal Stopping, PAD Affect & MAUA

### 4.1 Uncertainty-Penalized Optimal Stopping (`arbitration/timing.py`)
Given receptivity $R_t \in [0, 1]$ (forced to $0.0$ during active calls, screen sharing, or full-screen presentations), risk-adjusted expected utility at step $k$ and backward induction $W_k$ determine whether to act immediately:

$$
EU_k = \mathbb{E}[EU_k] - \gamma_{\text{var}} \cdot \text{Var}(R_k), \qquad W_k = \max(EU_k,\; W_{k+1} - c_{\text{wait}})
$$

$$
\text{Act Now} \iff EU_0 \ge W_1 - c_{\text{wait}}
$$

### 4.2 PAD Dimensional Affect & Homeostatic Decay (`awareness/proactive/`)
Emotional state evolves inside Mehrabian's 3D **Pleasure-Arousal-Dominance (PAD)** space:

$$
\mathbf{S}(t) = \begin{bmatrix} P(t) \\ A(t) \\ D(t) \end{bmatrix} \in [-1.0, 1.0] \times [0.0, 1.0] \times [0.0, 1.0]
$$

Without stimuli, perturbations decay toward baseline $\mathbf{S}_{\text{baseline}}$ with half-life $t_{1/2} = 12.0\text{ min}$, while six motivational drives $\mathbf{d} = [d_{\text{curiosity}}, d_{\text{protect}}, d_{\text{loyalty}}, d_{\text{mastery}}, d_{\text{empathy}}, d_{\text{playful}}]^T$ decay with half-life $2.5 \cdot t_{1/2} = 30.0\text{ min}$:

$$
\mathbf{S}(t) = \mathbf{S}_{\text{baseline}} + \left(\mathbf{S}(t - \Delta t) - \mathbf{S}_{\text{baseline}}\right) \cdot \exp\left(-0.69315 \cdot \frac{\Delta t}{t_{1/2}}\right)
$$

$$
d_i(t) = d_{0, i} + \left(d_i(t - \Delta t) - d_{0, i}\right) \cdot \exp\left(-0.69315 \cdot \frac{\Delta t}{2.5 \cdot t_{1/2}}\right)
$$

Circadian phase modulation adjusts arousal scale $A_{\text{scale}}$ and vocal threshold offset $\Delta_{\text{thresh}}$ by local hour $H \in [0, 24)$:

$$
f_{\text{circadian}}(H) =
\begin{cases}
(0.40, +0.15, \text{deep night}), & 0 \le H < 6 \\
(0.70, +0.05, \text{morning}), & 6 \le H < 10 \\
(1.00, +0.00, \text{peak morning}), & 10 \le H < 14 \\
(0.85, +0.03, \text{afternoon}), & 14 \le H < 17 \\
(0.75, +0.08, \text{evening}), & 17 \le H < 21 \\
(0.50, +0.12, \text{late night}), & 21 \le H < 24
\end{cases}
$$

### 4.3 Multi-Attribute Utility Arbiter (MAUA)
Every candidate action $a \in \{\text{VOICE}, \text{SHADOW}, \text{HUD}, \text{AURA}, \text{SUPPRESS}\}$ is scored by $U(a) \in [-1.0, 1.0]$:

$$
U(a) = \text{Reward}_{\text{base}}(a) - \text{Cost}_{\text{interrupt}}(a) + B_{\text{urgency}}(a) + M_{\text{affect}}(a) + B_{\text{drive}}(a)
$$

$$
\text{Reward}_{\text{base}}(a) = V(a) \cdot C(a) \cdot \left(0.8 + 0.4 \cdot \text{clip}(A_{\text{hist}}, 0.0, 1.0)\right)
$$

$$
\text{Cost}_{\text{interrupt}}(a) = \left(P_a + \mathbb{I}[a = \text{VOICE}] \cdot \Delta_{\text{circadian}}\right) \cdot (0.3 + 0.7 \cdot L_{\text{cog}})
$$

with channel penalties $P_{\text{VOICE}} = 0.40,\; P_{\text{SHADOW}} = 0.20,\; P_{\text{HUD}} = 0.10,\; P_{\text{AURA}} = 0.02,\; P_{\text{SUPPRESS}} = 0.00$, urgency bonus $B_{\text{urgency}}(a) = 0.4\,\mu_{\text{urgency}}$, affect modifier $M_{\text{affect}}(a) = 0.25\,(A(t) - 0.2)$, and drive bonus:

$$
B_{\text{drive}}(a) =
\begin{cases}
0.15\,(d_{\text{curiosity}} - 0.5) + 0.10\,(d_{\text{mastery}} - 0.5), & a = \text{SHADOW} \\
0.20\,(d_{\text{protect}} - 0.5), & \mu_{\text{urgency}} \ge 0.8 \\
-0.18\,d_{\text{empathy}} \cdot L_{\text{cog}}, & a = \text{VOICE} \land L_{\text{cog}} > 0.65 \\
0.10\,(d_{\text{playful}} - 0.4), & a = \text{VOICE} \land L_{\text{cog}} < 0.35 \\
0.12\,(d_{\text{empathy}} - 0.5), & a = \text{AURA}
\end{cases}
$$

---

## 5. Online Learning & Calibration (`learning/bandit.py`, `dual_ascent.py`)

### 5.1 Contextual LinUCB & Thompson Sampling
`ContextualLinUCBBandit` selects timing across five delay arms $\mathcal{D} = \{\text{now}, \text{5m}, \text{15m}, \text{60m}, \text{breakpoint}\}$ via disjoint ridge regression:

$$
\hat{\boldsymbol{\theta}}_a = \mathbf{A}_a^{-1} \mathbf{b}_a, \qquad \text{UCB}_t(a) = \hat{\boldsymbol{\theta}}_a^T \mathbf{x}_t + \alpha_{\text{UCB}} \sqrt{\mathbf{x}_t^T \mathbf{A}_a^{-1} \mathbf{x}_t}
$$

Propensities $P(\text{arm} \mid \mathbf{x}_t)$ are logged for Doubly Robust Off-Policy Evaluation (OPE), while `ThompsonActionBandit` updates channel utility $P(\text{useful} \mid \text{action}, \text{intent}) \sim \text{Beta}(\alpha_{a,i}, \beta_{a,i})$.

### 5.2 Two-Way Dual-Ascent Controller ("No Silence Collapse")
Exponential moving averages ($\rho = 0.05$) of annoyance $x_{\text{annoy}}$ and missed critical signals $x_{\text{miss}}$ drive two bounded Lagrangian multipliers ($\eta = 0.005$, $\text{leak} = 0.002$, $\lambda_{\max} = 0.15$):

$$
\hat{a} \leftarrow (1 - \rho)\hat{a} + \rho x_{\text{annoy}}, \qquad \hat{m} \leftarrow (1 - \rho)\hat{m} + \rho x_{\text{miss}}
$$

$$
\lambda_a \leftarrow \text{clip}\left((1 - \text{leak})\lambda_a + \eta(\hat{a} - \alpha_{\text{annoy}}),\; 0,\; \lambda_{\max}\right)
$$

$$
\lambda_m \leftarrow \text{clip}\left((1 - \text{leak})\lambda_m + \eta(\hat{m} - \beta_{\text{miss}}),\; 0,\; \lambda_{\max}\right)
$$

$$
\theta_{\text{eff}} = \text{clip}\left(\theta_{\text{base}} + \lambda_a - \lambda_m,\; \theta_{\text{base}} - 0.15,\; \theta_{\text{single}} - 0.05\right)
$$

---

## 6. Diurnal-Weekend Hawkes Arrival & BH-FDR Absence Model (`sensory/hawkes.py`)

For contact $c$ in hour $b \in \{0,\dots,23\}$ partitioned across weekday vs. weekend ($2 \times 24$ strata), the Bayesian-smoothed arrival rate, self-exciting Hawkes intensity ($\alpha_H = 0.35$, $\beta_H = 0.80\text{ hr}^{-1}$), and survival p-value are:

$$
\mu_{c, b} = \frac{N_{c, b} + \alpha_0}{E_{c, b} + \beta_0}, \qquad \alpha_0 = 0.10,\; \beta_0 = 1.00
$$

$$
\lambda_c(t) = \mu_{c, b(t)} + \sum_{t_i < t} \alpha_H \exp\left(-\beta_H (t - t_i)\right), \qquad p_c = \exp\left(-\int_{t_{\text{last}}}^{t} \lambda_c(u)\,du\right)
$$

Across $m$ contacts sorted by $p_{(1)} \le \dots \le p_{(m)}$, anomalous silence is flagged up to the largest $k$ satisfying Benjamini-Hochberg FDR control at $q_{\text{FDR}} = 0.05$:

$$
p_{(k)} \le \frac{k}{m}\,q_{\text{FDR}}
$$

---

## 7. Hybrid Associative Memory & MMR Packing (`memory/hybrid_retrieval.py`)

`HybridAssociativeRetriever` unifies **M2 (Episodic)**, **M3 (Semantic)**, and **M4 (Epistemic Knowledge Graph)** memories via:

$$
\text{Score}(m) = 0.35 \cos(\mathbf{q}, \mathbf{v}_m) + 0.30\,\pi_{\text{PPR}}(m) + 0.15\,\text{Retention}_m(t) + 0.20\,I_m
$$

Candidates are reranked with Maximal Marginal Relevance ($\lambda_{\text{MMR}} = 0.70$) and packed via token-budget knapsack selection ($\le 1500$ tokens):

$$
\text{MMR}(m) = \lambda_{\text{MMR}} \cdot \text{Score}(m) - (1 - \lambda_{\text{MMR}}) \max_{s \in \mathcal{S}} \cos(\mathbf{v}_m, \mathbf{v}_s)
$$
