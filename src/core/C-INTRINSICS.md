# C-INTRINSICS — Current Human Intrinsics in A.Y.U.

> **Status:** Implemented & Active in Codebase  
> **Companion Doc:** [`F-INTRINSICS.md`](./F-INTRINSICS.md) (Upcoming / Yet-to-Implement Roadmap)

This document catalogs every human-like intrinsic, affective model, social instinct, cognitive memory mechanism, and adaptive learning loop **currently implemented** in A.Y.U.

> **Manual Promotion Rule:** When an intrinsic from `F-INTRINSICS.md` is implemented and merged via PR, manually move its specification from `F-INTRINSICS.md` into this file with its exact module path(s), class/function names, configuration knobs, and verification tests.

---

## 1. Affective State & Emotional Inertia

| Intrinsic | What It Does | Module & Symbols | Key Knobs / Mechanics |
| :--- | :--- | :--- | :--- |
| **Emotional Inertia & Care Stance** | Maintains A.Y.U.'s felt emotional & relational state (`valence`, `arousal`, `stress_load`, `social_warmth`) with smooth exponential inertia so mood never whiplashes between ticks. Selects a `CareStance` (`PROTECTIVE_SILENCE`, `GENTLE_EMPATHY`, `CALM_ANCHOR`, `ENCOURAGING_PARTNER`, `CURIOUS_COMPANION`, `WARM_PRESENCE`). | `src/brain/awareness/proactive/emotion.py` — `AffectiveStateEngine`, `AffectiveState`, `CareStance` | `tau_inertia_s = 300.0`, late-night work fatigue (`>= 23:00` or `< 05:00`), recovery boost after peak frustration drops |
| **PAD Affect & Motivational Drives** | Models Pleasure–Arousal–Dominance (PAD) homeostasis alongside 6 motivational drives and 6 circadian phases. | `src/brain/awareness/README.md`, `src/brain/cognitive/core/state.py` — `CognitiveStateSnapshot`, `CognitiveStateManager` | PAD decay ($t_{1/2} = 12\text{ min}$), motivational drives ($t_{1/2} = 30\text{ min}$) |

---

## 2. Multi-Signal User Mood & Frustration Sensing

| Intrinsic | What It Does | Module & Symbols | Key Knobs / Mechanics |
| :--- | :--- | :--- | :--- |
| **PAD User Mood & Frustration Engine** | Estimates real-time user `pleasure`, `arousal`, `dominance`, `frustration_score`, `mood_label`, and `dominant_driver` (`error_loop`, `ping_pong`, `vocal_stress`, `input_agitation`, `negative_text`, `fatigue_strain`). | `src/brain/awareness/proactive/sensory/user_mood.py` — `UserMoodEngine`, `UserMoodSnapshot` | Weighted in `.config/config/ai/weights.json` (`frustration_signals`) & `src/core/weights.py`; thresholds in `proactive_mood` (`src/core/thresholds.py`) |
| **Sensory Presence & Flow Detection** | Tracks `UserFlowState` (`DEEP_FLOW`, `TASK_BREAKPOINT`, `IDLE_PRESENT`, `RETURNED_FROM_AWAY`, etc.), call/screen-sharing vetoes, and continuous work duration. | `src/brain/awareness/proactive/situation.py` — `SituationEngine`<br>`src/brain/awareness/proactive/sensory/presence_signals.py` — `SensoryPresenceSignals` | `active_pc_idle_threshold_s`, `is_screen_sharing`, `acoustic_receptivity` |

---

## 3. Social Etiquette, Pre-Speech Reasoning & Tone

| Intrinsic | What It Does | Module & Symbols | Key Knobs / Mechanics |
| :--- | :--- | :--- | :--- |
| **Pre-Speech Deliberative Reasoning** | Executes a 3-question inner check (*Why speak? How is the user feeling? What tone & brevity fit?*) before any proactive output, producing an inspectable `ReasoningTrace` that can approve, tone-shift, downgrade to HUD/Aura, or hold silently. | `src/brain/awareness/proactive/reasoning.py` — `PreSpeechReasoner`, `ReasoningTrace` | `should_deliver`, `chosen_tier`, `tone_directive` |
| **Companion Phrasing & Openers** | Shapes proactive turns into natural, flow-aware human phrasing (e.g., gentle check-ins under `GENTLE_EMPATHY`, welcome-back summaries on `RETURNED_FROM_AWAY`, origin tags `[Phone]` / `[PC]`). | `src/brain/awareness/proactive/delivery/companion_phrasing.py` — `CompanionPhrasing` | `ModalityTier` routing (`SILENT_RECORD`, `ORB_AURA_PULSE`, `HUD_WHISPER`, `SOFT_VOICE_NUDGE`, `URGENT_VOICE_INTERRUPT`) |
| **Social Policy, Staging & Anti-Nagging** | Holds non-emergency alerts in a staging buffer during `DEEP_FLOW`/calls, coalesces multiple updates into one natural summary, and applies exponential anti-nagging backoff on dismissals or ignored dispatches. | `src/brain/awareness/proactive/social_policy.py` — `SocialPolicyEngine`<br>`src/brain/cognitive/arbitration/escalation.py` — `EscalationManager` | `min_voice_gap_s`, `base_cooldown_s`, backoff up to `8x`, `max_staging_items = 24` |
| **Vocal Tone & Sarcasm Safety Guardrail** | Maps PAD + `AffectiveState` into a `ToneProfile` with hysteresis (`hold_window_s = 45.0`) and immediate bypass for empathy/safety presets (`GENTLE_EMPATHY`, `CALM_ANCHOR`, `DISCREET_WHISPER`) so A.Y.U. never sounds sarcastic during stress. | `src/speech/tone/engine.py` — `ToneEngine`<br>`src/speech/tone/profiles.py` — `TonePreset`, `ToneProfile` | Supports explicit user overrides with TTL (`ttl_s = 1800.0`) |
| **Social Addressee Intent Gate** | Distinguishes speech directed at A.Y.U. from human-to-human peer chatter using imperative/interrogative cues, follow-up continuity, and peer vocative/idiom penalties. | `src/speech/filters/intent_classifier.py` — `ContentIntentClassifier`, `AdaptiveIntentClassifier`, `IntentClassificationResult` | `speech_intent_weights` in `.config/config/ai/weights.json` (`peer_vocative_penalty`, `peer_idiom_penalty`, `peer_collision_damping`) |
| **Social & Informative Message Signals** | Filters and surfaces relevant chat/social notifications with spoken sender formatting and informativeness scoring. | `src/brain/awareness/proactive/communication/social_signals.py` — `CommunicationSocialSignals`<br>`src/brain/cognitive/attention/informative_detector.py` — `InformativeMessageDetector` | `informative_low_threshold`, `informative_high_threshold` |

---

## 4. Temporal, Circadian & Continuity Intrinsics

| Intrinsic | What It Does | Module & Symbols | Key Knobs / Mechanics |
| :--- | :--- | :--- | :--- |
| **Temporal & Circadian Wellness Pacing** | Delivers morning orientation, deep-work break nudges, routine-aware late-night care, and end-of-day wrap-ups exclusively at natural breakpoint transitions. | `src/brain/awareness/proactive/temporal/rhythm_signals.py` — `TemporalRhythmSignals` | `deep_work_break_after_s`, `morning_start_hour`, `morning_end_hour`, persisted daily markers |
| **Context-Aware Startup Greeting** | Greets the user on boot based on time of day, `USER.md`/`MEMORIES.md` identity, and recent tail context without double-greeting. | `src/brain/awareness/proactive/startup.py` — `StartupGreeter`, `StartupContext` | `DEFAULT_STARTUP_STATE_FILE` |

---

## 5. Cognitive Memory, Theory of Mind & Attention

| Intrinsic | What It Does | Module & Symbols | Key Knobs / Mechanics |
| :--- | :--- | :--- | :--- |
| **Theory-of-Mind Exposure Tracking** | Estimates what the user already knows ($K_f(t) \in [0, 1]$) via dwell time and `seen_through` watermarks per thread, preventing redundant alerts while exempting new messages, open commitments, and urgent deadlines ($\le 6\text{h}$). | `src/brain/cognitive/memory/tom.py` — `ExposureTracker` | `D0 = 5.0`, `TAU_D = 15.0`, mobile semantics (`MOBILE_OPENED`, `MOBILE_REPLIED`, `MOBILE_DISMISSED`) |
| **Prospective Memory (Future Intentions)** | Tracks context-cued future intentions (*"Remember to do Y when X happens"*) across time, person, app, breakpoint, and topic triggers with deadline escalation and exponential snooze backoff. | `src/brain/cognitive/memory/prospective.py` — `ProspectiveMemoryManager`, `Intention` | `base_snooze_delay_sec = 600.0`, `max_snooze_count = 4` |
| **Bi-Temporal Epistemic Knowledge Graph** | Stores multi-hop relational memory (`Person`, `Project`, `Task`, `File`, `Org`, `Place`) with `valid_from`/`valid_to` versioning, hub-discounted Personalized PageRank, and synaptic decay. | `src/brain/cognitive/memory/epistemic_graph.py` — `EpistemicKnowledgeGraph`, `KGNode`, `KGEdge` | `tau_edge_days = 30.0`, entity alias resolution with undo log |
| **Commitment Tracking** | Detects and persists user/AI commitments and deadlines in a durable journal. | `src/brain/cognitive/memory/commitment_engine.py` — `CommitmentLedger`, `Commitment`, `DurableJournal` | Deadline extraction & exemption integration with ToM |
| **Episodic, Working Focus & Session Baseline** | Maintains hot/cold episodic memory, active working-memory focus items, and per-session baseline expectations. | `src/brain/cognitive/memory/episodic.py` — `EpisodicMemoryManager`<br>`src/brain/cognitive/memory/focus.py` — `WorkingFocusManager`<br>`src/brain/cognitive/memory/session_baseline.py` — `SessionBaseline` | Hot index + cold archive |
| **Salience, Situations & Expectation Monitoring** | Scores incoming event salience with bounded trust, aggregates evidence into `Situation` objects, resolves completed situations, and flags overdue expectations. | `src/brain/cognitive/attention/salience.py` — `SalienceEngine`, `BoundedTrustSalienceEngine`<br>`src/brain/cognitive/attention/situations.py` — `SituationStore`<br>`src/brain/cognitive/attention/expectation_monitor.py` — `ExpectationMonitor`<br>`src/brain/cognitive/attention/resolution.py` — `ResolutionEngine` | `TokenBucket`, `PlattCalibrator`, `QuarantineGate` |

---

## 6. Adaptive Learning, Weights & Guardrails

| Intrinsic | What It Does | Module & Symbols | Key Knobs / Mechanics |
| :--- | :--- | :--- | :--- |
| **Online Feedback & Preference Auto-Tuning** | Tunes proactive category affinities, annoyance/miss dual thresholds, and platform preferences from real user outcomes (acted vs. dismissed). | `src/brain/awareness/proactive/preference_tuner.py` — `PreferenceAutoTuner`<br>`src/brain/cognitive/learning/` (`bandit.py`, `dual_ascent.py`, `feedback_router.py`, `propensity_log.py`, `shadow_mode.py`, `uplift_review.py`) | `schedule_weights_update()` in `src/core/weights.py` |
| **Safety Bounds, Vetoes & Egress Sanitization** | Clamps all auto-tuned weights/thresholds within safe bounds, enforces voice/privacy vetoes, gates irreversible tool actions, and scrubs secrets on egress. | `src/core/guardrails.py` — `THRESHOLD_BOUNDS`, `WEIGHT_BOUNDS`, `evaluate_voice_guardrail`, `authorize_tool_safe`, `sanitize_egress_text`<br>`src/core/thresholds.py`, `src/core/weights.py` | Hot-reloaded from `.config/config/ai/thresholds.json` & `weights.json` |
| **Identity & Soul Anchoring** | Defines A.Y.U.'s core identity, sensory delineation (webcam vs. screen), tone stability, and memory tier hierarchy (`SOUL.md`, `USER.md`, `MEMORIES.md`, `memory.db`). | `src/brain/memory/vault/raw/SOUL.md` | Semi-permanent; updated only on explicit user command |

