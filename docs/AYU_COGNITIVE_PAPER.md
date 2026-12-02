# A.Y.U.: A Local-First Neuro-Symbolic Architecture for Full-Duplex Affective Companionship and Bounded Autonomous Agency

> **Technical Research Paper & Mathematical Specification**
> **Subsystem Scope**: `src/brain/` (`cognitive/`, `awareness/`, `memory/`), `src/speech/`, `src/face/`
> **Status**: Active Research & Engineering Draft

---

## Abstract

Conventional desktop assistants operate as stateless request-response wrappers around cloud LLM endpoints: they wait for explicit text/voice prompts, execute a single-pass completion, and discard temporal, affective, and environmental context between turns. **A.Y.U.** (Autonomous Paired Intelligence & Cyber-Terminal Companion) replaces this passive loop with a **local-first, full-duplex neuro-symbolic cognitive architecture**. It integrates: (1) continuous 16 kHz/24 kHz multimodal streaming with orthogonal acoustic echo subspace projection; (2) a continuous Pleasure-Arousal-Dominance (PAD) affect model with circadian modulation; (3) a Multi-Attribute Utility Arbiter (MAUA) gated by a two-way Lagrangian dual-ascent controller that prevents "silence collapse"; (4) a diurnal-weekend Hawkes point-process absence detector with Benjamini-Hochberg False Discovery Rate (FDR) control; and (5) real-time 3D facial viseme synthesis driven by dual phonetic-spectral interpolation.

---

## 1. Computational Affect & Homeostatic Decay (PAD Space)

A.Y.U.'s emotional state is represented as a continuous vector inside Albert Mehrabian's 3-dimensional **Pleasure-Arousal-Dominance (PAD)** space:

$$\mathbf{S}(t) = \begin{bmatrix} P(t) \\ A(t) \\ D(t) \end{bmatrix} \in [-1.0, 1.0] \times [0.0, 1.0] \times [0.0, 1.0]$$

### 1.1 Homeostatic Decay
In the absence of external stimuli, emotional perturbations decay exponentially back to the baseline personality vector $\mathbf{S}_{\text{baseline}} = [P_0, A_0, D_0]^T$ with half-life $t_{1/2} = 12.0\text{ minutes}$:

$$\lambda = \frac{\ln(2)}{t_{1/2}} \approx \frac{0.69315}{12.0} \approx 0.05776\text{ min}^{-1}$$

$$\text{decay}(\Delta t) = \exp\left(-0.69315 \cdot \frac{\Delta t}{t_{1/2}}\right)$$

$$\mathbf{S}(t) = \mathbf{S}_{\text{baseline}} + \left(\mathbf{S}(t - \Delta t) - \mathbf{S}_{\text{baseline}}\right) \cdot \text{decay}(\Delta t)$$

### 1.2 Motivational Drives Homeostasis
Six primary cognitive drives $\mathbf{d} = [d_{\text{curiosity}}, d_{\text{protect}}, d_{\text{loyalty}}, d_{\text{mastery}}, d_{\text{empathy}}, d_{\text{playful}}]^T$ decay with a slower time constant $t_{\text{drive}} = 2.5 \cdot t_{1/2} = 30.0\text{ minutes}$:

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
   where $V(a) \in [0, 1]$ is intrinsic value, $C(a) \in [0, 1]$ is model confidence, and $A_{\text{hist}}$ is historical operator acceptance for channel $a$.

2. **Cognitive-Load-Weighted Interruption Cost**:
   $$\text{Cost}_{\text{interrupt}}(a) = \left(P_a + \mathbb{I}[a = \text{VOICE}] \cdot \Delta_{\text{circadian}}\right) \cdot (0.3 + 0.7 \cdot L_{\text{cog}})$$
   with channel penalties $P_{\text{VOICE}} = 0.40,\; P_{\text{SHADOW}} = 0.20,\; P_{\text{HUD}} = 0.10,\; P_{\text{AURA}} = 0.02,\; P_{\text{SUPPRESS}} = 0.00$, and $L_{\text{cog}} \in [0, 1]$ measuring operator cognitive load.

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

## 3. Diurnal-Weekend Hawkes Arrival & BH-FDR Absence Model

Implemented in [`src/brain/cognitive/sensory/hawkes.py`](../src/brain/cognitive/sensory/hawkes.py), this module detects anomalous communication silences without triggering weekend false alarms.

### 3.1 Exposure-Normalized Base Rate
For contact $c$ in diurnal bin $b \in \{0,\dots,23\}$ (partitioned across weekday vs. weekend, yielding $2 \times 24$ strata), the Bayesian-smoothed arrival rate is:

$$\mu_{c, b} = \frac{N_{c, b} + \alpha_0}{E_{c, b} + \beta_0}, \qquad \alpha_0 = 0.10,\; \beta_0 = 1.00$$

where $N_{c, b}$ is the observed event count and $E_{c, b}$ is cumulative exposure hours.

### 3.2 Self-Exciting Hawkes Intensity & Survival Probability
Conversation bursts exhibit temporal clustering modeled by an exponential Hawkes kernel ($\alpha_H = 0.35$, $\beta_H = 0.80\text{ hr}^{-1}$):

$$\lambda_c(t) = \mu_{c, b(t)} + \sum_{t_i < t} \alpha_H \exp\left(-\beta_H (t - t_i)\right)$$

The survival probability (p-value of observing no arrival since $t_{\text{last}}$) is:

$$p_c = \exp\left(-\int_{t_{\text{last}}}^{t} \lambda_c(u)\,du\right)$$

### 3.3 Benjamini-Hochberg FDR Control
Across $m$ monitored contacts sorted by $p_{(1)} \le p_{(2)} \le \dots \le p_{(m)}$, an absence anomaly is flagged up to the largest $k$ satisfying:

$$p_{(k)} \le \frac{k}{m} q_{\text{FDR}}, \qquad q_{\text{FDR}} = 0.05$$

---

## 4. Two-Way Dual-Ascent Threshold Controller ("No Silence Collapse")

Implemented in [`src/brain/cognitive/learning/dual_ascent.py`](../src/brain/cognitive/learning/dual_ascent.py), this controller prevents proactive agents from either spamming the user or decaying into permanent silence.

Let $\hat{a}$ and $\hat{m}$ be exponential moving averages ($\rho = 0.05$) of user annoyance $x_{\text{annoy}} \in \{0, 1\}$ and missed critical signals $x_{\text{miss}} \in \{0, 1\}$:

$$\hat{a} \leftarrow (1 - \rho)\hat{a} + \rho x_{\text{annoy}}, \qquad \hat{m} \leftarrow (1 - \rho)\hat{m} + \rho x_{\text{miss}}$$

Two bounded Lagrangian multipliers ($\eta = 0.005$, $\text{leak} = 0.002$, $\lambda_{\max} = 0.15$) enforce constraints $\hat{a} \le \alpha_{\text{annoy}}$ and $\hat{m} \le \beta_{\text{miss}}$:

$$\lambda_a \leftarrow \text{clip}\left((1 - \text{leak})\lambda_a + \eta(\hat{a} - \alpha_{\text{annoy}}),\; 0,\; \lambda_{\max}\right)$$
$$\lambda_m \leftarrow \text{clip}\left((1 - \text{leak})\lambda_m + \eta(\hat{m} - \beta_{\text{miss}}),\; 0,\; \lambda_{\max}\right)$$

The effective salience threshold $\theta_{\text{eff}}$ is clamped within a $\pm 0.15$ band around the user's baseline knob $\theta_{\text{base}}$:

$$\theta_{\text{eff}} = \text{clip}\left(\theta_{\text{base}} + \lambda_a - \lambda_m,\; \theta_{\text{base}} - 0.15,\; \theta_{\text{single}} - 0.05\right)$$

---

## 5. Acoustic DSP & 3D Facial Viseme Synthesis

### 5.1 EchoGuard Orthogonal Subspace Projection ([`src/speech/echo.py`](../src/speech/echo.py))
For a 1024-sample PCM frame at $f_s = 16\text{ kHz}$, Hanning-windowed FFT magnitudes $X[k]$ are integrated across 8 psychoacoustic bands $B_b$ to form $\mathbf{m} \in \mathbb{R}_{\ge 0}^8$. Against speaker ring-buffer vectors $\mathbf{r}_k$ within latency $\Delta t \in [0.030, 0.450]\text{ s}$:

$$\alpha_k = \max\left(0, \frac{\mathbf{m} \cdot \mathbf{r}_k}{\|\mathbf{r}_k\|^2_2}\right), \qquad \mathbf{e}_{\text{res}, k} = \max\left(\mathbf{m} - \alpha_k \mathbf{r}_k, \mathbf{0}\right), \qquad R^* = \min_{k \in \mathcal{H}} \frac{\|\mathbf{e}_{\text{res}, k}\|_1}{\|\mathbf{m}\|_1}$$

Adaptive noise floor calibration uses rolling 20th/80th percentiles:

$$\Theta_{\text{speech}} = \max\left(0.15,\; 1.15 \cdot \text{Percentile}_{80}(\{R^*_t\})\right)$$

### 5.2 Spectral Formant & Asymmetric Viseme Blending ([`src/face/`](../src/face))
Downstream 24 kHz PCM frames are fused with Gemini Live transcript tokens via convex interpolation and asymmetric exponential smoothing ($\tau_{\text{open}} = 40\text{ ms}$, $\tau_{\text{shut}} = 25\text{ ms}$, $\tau_{\text{rest}} = 70\text{ ms}$):

$$\text{Open}_{\text{blend}} = 0.72 \cdot \text{Open}_{\text{text}} + 0.28 \cdot \text{Open}_{\text{audio}}, \qquad \text{Width}_{\text{blend}} = 0.78 \cdot \text{Width}_{\text{text}} + 0.22 \cdot \text{Width}_{\text{audio}}$$
$$\alpha(\Delta t, \tau) = 1 - \exp\left(-\frac{\Delta t}{\tau}\right)$$

