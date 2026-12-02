# A.Y.U. Brain Architecture (`src/brain/`): Mathematical Foundations of Affective Agency, Online Learning, and Associative Memory

> **Scope**: `src/brain/` (`cognitive/`, `awareness/`, `memory/`)
> **Status**: Active Research & Engineering Specification

---

## Abstract

`src/brain/` implements A.Y.U.'s neuro-symbolic cognitive core. Rather than relying on stateless prompt loops, it models human-like timing, memory, and social tact through six coupled mathematical subsystems: (1) **PAD Dimensional Affect & Homeostatic Decay**; (2) **Multi-Attribute Utility Arbitration (MAUA)**; (3) **Monotone Dual-Path Salience with Platt Calibration & Stakes-Laundering Bounds**; (4) **Contextual LinUCB & Thompson Sampling Bandits** over delay arms; (5) a **Two-Way Lagrangian Dual-Ascent Controller** preventing "silence collapse"; (6) a **Diurnal-Weekend Hawkes Point-Process Absence Detector** with Benjamini-Hochberg FDR control; and (7) **Hybrid Associative Memory Retrieval** fusing cosine similarity, Personalized PageRank ($\pi_{\text{PPR}}$), retention decay, and Maximal Marginal Relevance (MMR).

---

## 1. Computational Affect & Homeostatic Decay (PAD Space)

A.Y.U.'s emotional state evolves continuously inside Mehrabian's 3-dimensional **Pleasure-Arousal-Dominance (PAD)** space:

$$\mathbf{S}(t) = \begin{bmatrix} P(t) \\ A(t) \\ D(t) \end{bmatrix} \in [-1.0, 1.0] \times [0.0, 1.0] \times [0.0, 1.0]$$

### 1.1 Homeostatic Decay
Without external stimuli, emotional perturbations decay exponentially toward baseline $\mathbf{S}_{\text{baseline}} = [P_0, A_0, D_0]^T$ with half-life $t_{1/2} = 12.0\text{ min}$:

$$\lambda = \frac{\ln(2)}{t_{1/2}} \approx 0.05776\text{ min}^{-1}, \qquad \text{decay}(\Delta t) = \exp\left(-0.69315 \cdot \frac{\Delta t}{t_{1/2}}\right)$$

$$\mathbf{S}(t) = \mathbf{S}_{\text{baseline}} + \left(\mathbf{S}(t - \Delta t) - \mathbf{S}_{\text{baseline}}\right) \cdot \text{decay}(\Delta t)$$

### 1.2 Motivational Drives Homeostasis
Six cognitive drives $\mathbf{d} = [d_{\text{curiosity}}, d_{\text{protect}}, d_{\text{loyalty}}, d_{\text{mastery}}, d_{\text{empathy}}, d_{\text{playful}}]^T$ decay with slower half-life $t_{\text{drive}} = 2.5 \cdot t_{1/2} = 30.0\text{ min}$:

$$d_i(t) = d_{0, i} + (d_i(t - \Delta t) - d_{0, i}) \cdot \exp\left(-0.69315 \cdot \frac{\Delta t}{2.5 \cdot t_{1/2}}\right)$$

### 1.3 Circadian Phase Modulation
Arousal scaling $A_{\text{scale}}$ and vocal interrupt threshold offsets $\Delta_{\text{thresh}}$ are piecewise-modulated by local wall-clock hour $H \in [0, 24)$:

$$f_{\text{circadian}}(H) = \begin{cases}
(0.40, +0.15, \text{deep\_night}), & 0 \le H < 6 \\
(0.70, +0.05, \text{morning}), & 6 \le H < 10 \\
(1.00, +0.00, \text{peak\_morning}), & 10 \le H < 14 \\
(0.85, +0.03, \text{afternoon}), & 14 \le H < 17 \\
(0.75, +0.08, \text{evening}), & 17 \le H < 21 \\
(0.50, +0.12, \text{late\_night}), & 21 \le H < 24
\end{cases}$$

---

## 2. Multi-Attribute Utility Arbiter (MAUA)

Every candidate proactive action $a \in \mathcal{A} = \{\text{VOICE}, \text{SHADOW}, \text{HUD}, \text{AURA}, \text{SUPPRESS}\}$ is scored by a bounded utility function $U(a) \in [-1.0, 1.0]$:

$$U(a) = \text{Reward}_{\text{base}}(a) - \text{Cost}_{\text{interrupt}}(a) + B_{\text{urgency}}(a) + M_{\text{affect}}(a) + B_{\text{drive}}(a)$$

1. **Calibrated Base Reward**:
   $$\beta_{\text{acc}} = 0.8 + 0.4 \cdot \text{clip}(A_{\text{hist}}, 0.0, 1.0), \qquad \text{Reward}_{\text{base}}(a) = V(a) \cdot C(a) \cdot \beta_{\text{acc}}$$
   where $V(a) \in [0, 1]$ is intrinsic value, $C(a) \in [0, 1]$ is confidence, and $A_{\text{hist}}$ is historical acceptance rate for channel $a$.

2. **Cognitive-Load-Weighted Interruption Cost**:
   $$\text{Cost}_{\text{interrupt}}(a) = \left(P_a + \mathbb{I}[a = \text{VOICE}] \cdot \Delta_{\text{circadian}}\right) \cdot (0.3 + 0.7 \cdot L_{\text{cog}})$$
   with channel penalties $P_{\text{VOICE}} = 0.40,\; P_{\text{SHADOW}} = 0.20,\; P_{\text{HUD}} = 0.10,\; P_{\text{AURA}} = 0.02,\; P_{\text{SUPPRESS}} = 0.00$, and operator cognitive load $L_{\text{cog}} \in [0, 1]$.

3. **Urgency & Arousal Scaling**:
   $$B_{\text{urgency}}(a) = \mu_{\text{urgency}} \cdot 0.4 \;\; (\mu_{\text{urgency}} \in \{0.2, 0.5, 0.8, 1.0\}), \qquad M_{\text{affect}}(a) = (A(t) - 0.2) \cdot 0.25$$

4. **Motivational Drive Bonus**:
   $$B_{\text{drive}}(a) = \begin{cases}
   (d_{\text{curiosity}} - 0.5) \cdot 0.15 + (d_{\text{mastery}} - 0.5) \cdot 0.10, & a = \text{SHADOW} \\
   (d_{\text{protect}} - 0.5) \cdot 0.20, & \mu_{\text{urgency}} \ge 0.8 \\
   -d_{\text{empathy}} \cdot L_{\text{cog}} \cdot 0.18, & a = \text{VOICE} \land L_{\text{cog}} > 0.65 \\
   (d_{\text{playful}} - 0.4) \cdot 0.10, & a = \text{VOICE} \land L_{\text{cog}} < 0.35 \\
   (d_{\text{empathy}} - 0.5) \cdot 0.12, & a = \text{AURA}
   \end{cases}$$

---

## 3. Monotone Dual-Path Salience & Stakes-Laundering Guard

Implemented in [`src/brain/cognitive/attention/salience.py`](../src/brain/cognitive/attention/salience.py), `SalienceEngine.evaluate()` enforces strict mathematical invariants:

1. **Monotonicity**: Increasing urgency $u$, source trust $\tau$, or critical stakes $s$ can never decrease output salience.
2. **Stakes-Laundering Guard**: Content-derived stakes from untrusted senders are hard-capped at $s_{\text{untrusted}} \le 0.84$, preventing external/prompt-injected messages from forcing open the critical attention lane.
3. **Platt-Calibrated Urgency**: Raw similarity scores $x$ are mapped to calibrated probabilities via L2-regularized logistic regression:
   $$p(x) = \sigma(a x + b) = \frac{1}{1 + \exp(-(ax + b))}$$
   fit by gradient descent on binary log-loss with L2 penalty $\lambda_{\text{L2}} = 10^{-3}$.
4. **Token-Bucketed Quarantine (`QuarantineGate`)**: Untrusted bursts are rate-limited by a continuous token bucket (capacity $= 2$, refill rate $= 1 / 4\text{ hr}$) and overflowed into a flagged digest—never silently dropped.

---

## 4. Contextual Bandits & Thompson Sampling (`src/brain/cognitive/learning/bandit.py`)

A.Y.U. learns *when* to act across five delay arms $\mathcal{D} = \{\text{delay\_now}, \text{delay\_5m}, \text{delay\_15m}, \text{delay\_60m}, \text{delay\_breakpoint}\}$ and *which channel* to use:

### 4.1 Disjoint Contextual LinUCB (Timing Selection)
For each arm $a \in \mathcal{D}$ with context feature vector $\mathbf{x}_t \in \mathbb{R}^d$, ridge-regularized parameters $(\mathbf{A}_a, \mathbf{b}_a)$ yield:

$$\hat{\boldsymbol{\theta}}_a = \mathbf{A}_a^{-1} \mathbf{b}_a, \qquad \text{UCB}_t(a) = \hat{\boldsymbol{\theta}}_a^T \mathbf{x}_t + \alpha_{\text{UCB}} \sqrt{\mathbf{x}_t^T \mathbf{A}_a^{-1} \mathbf{x}_t}$$

Every decision logs its exact propensity $P(\text{arm} \mid \mathbf{x}_t)$ for Doubly Robust Off-Policy Evaluation (OPE), while emergency events bypass exploration via a critical-lane override.

### 4.2 Beta-Bernoulli Thompson Sampling (Channel Selection)
`ThompsonActionBandit` models $P(\text{useful} \mid \text{action}, \text{intent}) \sim \text{Beta}(\alpha_{a,i}, \beta_{a,i})$ with conjugate updates on observed operator feedback.

---

## 5. Two-Way Dual-Ascent Threshold Controller ("No Silence Collapse")

Implemented in [`src/brain/cognitive/learning/dual_ascent.py`](../src/brain/cognitive/learning/dual_ascent.py), this controller prevents proactive policies from either spamming the operator or decaying into permanent silence.

Let $\hat{a}$ and $\hat{m}$ be exponential moving averages ($\rho = 0.05$) of user annoyance $x_{\text{annoy}} \in \{0, 1\}$ and missed critical signals $x_{\text{miss}} \in \{0, 1\}$:

$$\hat{a} \leftarrow (1 - \rho)\hat{a} + \rho x_{\text{annoy}}, \qquad \hat{m} \leftarrow (1 - \rho)\hat{m} + \rho x_{\text{miss}}$$

Two bounded Lagrangian multipliers ($\eta = 0.005$, $\text{leak} = 0.002$, $\lambda_{\max} = 0.15$) enforce constraints $\hat{a} \le \alpha_{\text{annoy}}$ and $\hat{m} \le \beta_{\text{miss}}$:

$$\lambda_a \leftarrow \text{clip}\left((1 - \text{leak})\lambda_a + \eta(\hat{a} - \alpha_{\text{annoy}}),\; 0,\; \lambda_{\max}\right)$$
$$\lambda_m \leftarrow \text{clip}\left((1 - \text{leak})\lambda_m + \eta(\hat{m} - \beta_{\text{miss}}),\; 0,\; \lambda_{\max}\right)$$

The effective salience threshold $\theta_{\text{eff}}$ is clamped within a $\pm 0.15$ band around the user's focus knob $\theta_{\text{base}}$:

$$\theta_{\text{eff}} = \text{clip}\left(\theta_{\text{base}} + \lambda_a - \lambda_m,\; \theta_{\text{base}} - 0.15,\; \theta_{\text{single}} - 0.05\right)$$

---

## 6. Diurnal-Weekend Hawkes Arrival & BH-FDR Absence Model

Implemented in [`src/brain/cognitive/sensory/hawkes.py`](../src/brain/cognitive/sensory/hawkes.py), this model detects anomalous communication silences without weekend false alarms.

### 6.1 Exposure-Normalized Base Rate
For contact $c$ in hour $b \in \{0,\dots,23\}$ partitioned across weekday vs. weekend ($2 \times 24$ strata), the Bayesian-smoothed arrival rate is:

$$\mu_{c, b} = \frac{N_{c, b} + \alpha_0}{E_{c, b} + \beta_0}, \qquad \alpha_0 = 0.10,\; \beta_0 = 1.00$$

### 6.2 Self-Exciting Hawkes Intensity & Survival Probability
Conversation bursts exhibit temporal clustering modeled by an exponential Hawkes kernel ($\alpha_H = 0.35$, $\beta_H = 0.80\text{ hr}^{-1}$):

$$\lambda_c(t) = \mu_{c, b(t)} + \sum_{t_i < t} \alpha_H \exp\left(-\beta_H (t - t_i)\right)$$

The survival probability (p-value of observing no arrival since $t_{\text{last}}$) is:

$$p_c = \exp\left(-\int_{t_{\text{last}}}^{t} \lambda_c(u)\,du\right)$$

### 6.3 Benjamini-Hochberg FDR Control
Across $m$ monitored contacts sorted by $p_{(1)} \le p_{(2)} \le \dots \le p_{(m)}$, an absence anomaly is flagged up to the largest $k$ satisfying:

$$p_{(k)} \le \frac{k}{m} q_{\text{FDR}}, \qquad q_{\text{FDR}} = 0.05$$

---

## 7. Hybrid Associative Memory Retrieval & MMR Packing

Implemented in [`src/brain/cognitive/memory/hybrid_retrieval.py`](../src/brain/cognitive/memory/hybrid_retrieval.py), `HybridAssociativeRetriever` unifies **M2 (Episodic)**, **M3 (Semantic)**, and **M4 (Epistemic Knowledge Graph)** memories.

### 7.1 Unified Associative Score
Each candidate memory item $m$ is scored by:

$$\text{Score}(m) = 0.35 \cos(\mathbf{q}, \mathbf{v}_m) + 0.30\,\pi_{\text{PPR}}(m) + 0.15\,\text{Retention}_m(t) + 0.20\,I_m$$

where $\cos(\mathbf{q}, \mathbf{v}_m)$ is unit-normalized embedding similarity, $\pi_{\text{PPR}}(m)$ is Personalized PageRank centrality on the epistemic graph, $\text{Retention}_m(t)$ is time-decayed memory strength, and $I_m$ is intrinsic importance.

### 7.2 Maximal Marginal Relevance (MMR) & Knapsack Packing
To avoid redundant context, candidates are reranked greedily with $\lambda_{\text{MMR}} = 0.70$:

$$\text{MMR}(m) = \lambda_{\text{MMR}} \cdot \text{Score}(m) - (1 - \lambda_{\text{MMR}}) \max_{s \in \mathcal{S}} \cos(\mathbf{v}_m, \mathbf{v}_s)$$

Finally, selected memories are packed via token-budget knapsack selection ($\le 1500$ tokens), prioritizing M3 semantic facts.
