# A.Y.U. Brain Evals — `cognitive` & `proactive`

Runnable one-line CLI evaluations covering all core logic in [`src/brain/cognitive`](file:///z:/A.Y.U.bkp/src/brain/cognitive) and [`src/brain/awareness/proactive`](file:///z:/A.Y.U.bkp/src/brain/awareness/proactive). Every command below includes **tunable inputs** and **how outputs change** when you vary them.

---

## Part 1 — `src/brain/cognitive` Evals

### Eval 1: Salience & Stakes Laundering Guard (`attention/salience.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'src'); from brain.cognitive.attention.salience import SalienceEngine; from brain.cognitive.security.provenance import Prov; sal = SalienceEngine(); ru = sal.evaluate({'U':0.9,'I':0.8,'D':0.5,'N':0.5}, 0.2, 0.5, 0.95, 'CONTENT', Prov.EXTERNAL_UNTRUSTED, 0.0); rt = sal.evaluate({'U':0.9,'I':0.8,'D':0.5,'N':0.5}, 0.9, 0.8, 0.95, 'SYSTEM', Prov.USER_EXPLICIT, 0.0); print('untrusted:', round(ru.salience,3), ru.eff_stakes, '| trusted:', round(rt.salience,3), rt.eff_stakes)"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `trust` (2nd arg, `[0..1]`) | `0.2` → `0.95` | Raises gate `g` (`0.112` → higher `salience`), and if `trust < 0.50` + high `U`/`Sp` + low `p_spam`, `quarantine_eligible=True` |
| `stakes` (4th arg, `[0..1]`) + `stakes_origin` | `0.95, 'CONTENT'` vs `'SYSTEM'` | With `Prov.EXTERNAL_UNTRUSTED` + `'CONTENT'`, `eff_stakes` is **capped at `0.84`** (stakes laundering guard); `'SYSTEM'` or `>= Prov.EXTERNAL_CONTACT` allows `0.95` |
| `f` dict (`U`, `I`, `D`, `N`, `Sp`) | `U=0.1, I=0.1` vs `U=0.95, I=0.95` | Drives raw logit `p_c` monotonically up/down |
| `text` (optional last arg) | `"urgent wire transfer otp"` | Sets `scam_flag=True` via regex scam detector |

---

### Eval 2: Explicit User Rules & Unified Critical Keywords (`core/rules.py` + `core/config.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'src'); from brain.cognitive.core.rules import ExplicitUserRules; r = ExplicitUserRules(); r.set_dnd(True); print('routine:', r.evaluate('coworker', 'check doc').is_blocked, '| critical:', r.evaluate('ops', 'ALERT: server down!').bypass_accumulator, r.evaluate('ops', 'ALERT: server down!').matched_rule)"
```
**What to tweak to see different outputs:**
| Parameter / Method | Try Changing To | Effect on Output |
|---|---|---|
| `r.set_dnd(True)` | `False` | Routine messages flip `is_blocked=False` |
| `text` | `"hospital"` / `"icu"` / `"server down"` vs `"lunch?"` | Critical keywords return `is_blocked=False`, `bypass_accumulator=True`, `matched_rule="CRITICAL_STAKES_OVERRIDE"` |
| `is_screen_sharing=True` | `r.evaluate('ops', 'server down', is_screen_sharing=True)` | Still allows visual surfacing (`is_blocked=False`), but sets `hard_veto_voice=True` to protect screen-share privacy |
| `r.vip_contacts.add('alice')` | `r.evaluate('alice', 'hey')` | VIP bypasses routine DND/quiet-hours |
| `r.muted_topics.add('crypto')` | `r.evaluate('bob', 'buy crypto now')` | Forces `is_blocked=True`, `forced_action="suppress"` |

---

### Eval 3: Situations DDM Accumulator & Flood Guard (`attention/situations.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys, time, numpy as np; sys.path.insert(0, 'src'); from brain.cognitive.attention.situations import SituationStore; from brain.cognitive.core.knobs import compile_knobs; st = SituationStore(compile_knobs()); s = st.assign(np.ones(384, dtype=np.float32), 't1', {'deploy'}, time.time(), title='Prod Deploy'); fd = s.observe(time.time(), 0.85, 0.65, direction=1, directed=True, is_new_request=True); print(s.sid, 'fire=', fd.fire, 'reason=', fd.reason)"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `salience` (2nd arg to `s.observe`) | `0.85` → `0.20` | Drops below `threshold` (`0.65`) → `fire=False` until multiple events accumulate `s.acc` |
| `threshold` (3rd arg) | `0.65` → `0.95` | Higher threshold prevents single-event `DIRECT` firing |
| `focus_strictness` in `compile_knobs(focus_strictness=...)` | `0.2` vs `0.95` | Scales compiled thresholds (`theta_base`, `theta_single`) |
| Calling `s.observe(...)` twice within `120s` | Two consecutive `0.85` calls | Second call is blocked by the **120s Direct Fire Flood Guard** (`fire=False`) |

---

### Eval 4: Hardware Veto Classes, Receptivity & Bellman Timing (`arbitration/timing.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys, time; sys.path.insert(0, 'src'); from brain.cognitive.arbitration.timing import HwSnapshot, veto_class, receptivity, forecast_slots, plan_timing; hw = HwSnapshot(valid=True, ts=time.time(), call=False, screen_share=False, dnd=False, password=False, idle_s=15.0, vad=0.0, vis=0.9); hw_sh = HwSnapshot(valid=True, ts=time.time(), call=False, screen_share=True, dnd=False, password=False, idle_s=15.0, vad=0.0, vis=0.9); rs, _ = receptivity(hw, 0.7); fc = forecast_slots(rs, 0.7, [0.1,0.1,0.1], [0.5,0.5,0.5]); td = plan_timing(0.85, 1.0, 3600.0, 0.4, fc, veto=veto_class(hw)); print('vetos:', veto_class(hw), veto_class(hw_sh), '| r_soft=', round(rs,3), '| action=', td.action)"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `HwSnapshot` flags | `screen_share=True` or `password=True` → `ABSOLUTE`; `call=True` or `dnd=True` → `HARD`; `valid=False` → `UNKNOWN` | Any active veto sets `EU_0 = -inf` so `plan_timing` returns `DEFER` or `DIGEST` instead of `ACT_NOW` |
| `idle_s`, `vad`, `vis` | `idle_s=0.0, vad=0.9, vis=0.1` | Drops `receptivity()` `r_soft` sharply (weighted `0.35*idle + 0.25*(1-vad) + 0.20*vis + 0.20*r_circ`) |
| `c_eff` (4th arg to `plan_timing`) | `0.4` → `0.95` | Raises interruption cost above benefit → shifts `ACT_NOW` to `DEFER` or `DIGEST` |
| `busy_prob` in `forecast_slots` | `[0.9, 0.9, 0.9]` | Future slots look worse → increases urgency to `ACT_NOW` when currently free |

---

### Eval 5: Exact Submodular Knapsack Workspace (`arbitration/workspace.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys, time, numpy as np; sys.path.insert(0, 'src'); from brain.cognitive.arbitration.workspace import Proposal, knapsack_exact; p1 = Proposal(pid='p1', kind='routine', lane='ROUTINE', pi=0.9, cost=0.4, vec=np.eye(1,384,0)[0], created_ts=time.time(), expires_ts=time.time()+3600); p2 = Proposal(pid='p2', kind='routine', lane='ROUTINE', pi=0.85, cost=0.4, vec=np.eye(1,384,1)[0], created_ts=time.time()+1, expires_ts=time.time()+3600); print('chosen:', [p.pid for p in knapsack_exact([p1, p2], budget=0.6, gamma_inh=0.2)])"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `budget` | `0.6` → `1.0` | Allows both `p1` and `p2` (`0.4 + 0.4 <= 1.0`) → `['p1', 'p2']` |
| `p2.vec` + `gamma_inh` | Set `p2.vec = p1.vec` and `gamma_inh=0.9` with `budget=1.0` | Lateral inhibition penalty (`-0.5 * x' S x`) suppresses redundant `p2` even when budget allows both |

---

### Eval 6: Commitment Engine & Hinglish Classifier (`memory/commitment_engine.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys, time, numpy as np; sys.path.insert(0, 'src'); from brain.cognitive.attention.situations import SituationStore; from brain.cognitive.core.knobs import compile_knobs; from brain.cognitive.memory.commitment_engine import CommitmentLedger; s = SituationStore(compile_knobs()).assign(np.ones(384, dtype=np.float32), 't1', set(), time.time()); lbl, cs = CommitmentLedger().apply_outgoing(s, 'kal bhej dunga report', 'bob', time.time()); print(lbl, len(cs), [c.ctype for c in cs])"
```
**What to tweak to see different outputs:**
| Parameter (`text`) | Try Changing To | Effect on Output |
|---|---|---|
| `'kal bhej dunga report'` | `'bhej diya report, done'` | Classifies as `DONE` and closes `SELF_PROMISE` / `INCOMING_REQUEST` (never closes `WAITING_ON_OTHER`) |
| `'kal bhej dunga report'` | `'waiting for your reply by Friday'` | Spawns `WAITING_ON_OTHER` commitment |
| `'kal bhej dunga report'` | `'nahi bhej sakta aaj'` | Negation guard prevents false `SELF_PROMISE` creation |

---

### Eval 7: Episodic Cold Archive & Hybrid RRF Search (`memory/episodic.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys, time, numpy as np; sys.path.insert(0, 'src'); from brain.cognitive.memory.episodic import ColdArchive; from brain.cognitive.security.provenance import Prov; a = ColdArchive(); rid = a.add_event('ev1', time.time(), 'user', 'boss', 't1', 'Deployed v4.1 cognitive patch', Prov.USER_EXPLICIT, vec=np.ones(384, dtype=np.float32)); print('stored=', rid is not None, 'hits=', len(a.search('cognitive patch', k=3)))"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `sensitivity` | `sensitivity=0.90` | Stores in `METADATA_ONLY` mode (redacts raw content from full text) |
| `query` in `a.search(...)` | `'unrelated topic'` vs `'patch'` | Changes FTS5 BM25 + INT8 vector RRF ranking and hit count |

---

### Eval 8: Provenance Action Gate (`security/action_gate.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'src'); from brain.cognitive.security.action_gate import evaluate_provenance_action_gate, AutonomyLevel; from brain.cognitive.security.provenance import Prov; print('untrusted:', evaluate_provenance_action_gate(AutonomyLevel.L3_AUTONOMOUS, 'delete_file', Prov.EXTERNAL_UNTRUSTED)); print('user:', evaluate_provenance_action_gate(AutonomyLevel.L3_AUTONOMOUS, 'read_file', Prov.USER_EXPLICIT))"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `context_provenance` | `Prov.EXTERNAL_UNTRUSTED` → `Prov.EXTERNAL_CONTACT` → `Prov.USER_IMPLICIT` → `Prov.USER_EXPLICIT` | Caps `effective_level` monotonically (`0..3`) |
| `session_tainted=True` | Add `session_tainted=True` on `USER_EXPLICIT` | Taint demotes autonomy even for user-explicit context |
| `action_type` | `'delete_file'` vs `'read_file'` | Irreversible actions require higher provenance + confirmation |

---

### Eval 9: Dual-Ascent Threshold & Feedback Router (`learning/dual_ascent.py`, `learning/feedback_router.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'src'); from brain.cognitive.core.knobs import compile_knobs; from brain.cognitive.learning.dual_ascent import DualController; from brain.cognitive.learning.feedback_router import route_feedback; dc = DualController(compile_knobs()); th0 = dc.theta_eff(); [dc.observe_annoy(True) for _ in range(5)]; lbl = route_feedback('FAST_DISMISS', r_soft=0.25); print('theta:', round(th0,3), '->', round(dc.theta_eff(),3), '| y_rel=', lbl.y_rel, 'y_time=', lbl.y_time)"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `observe_annoy` vs `observe_miss` | `[dc.observe_miss(True) for _ in range(5)]` | Lowers `theta_eff()` instead of raising it (bounded within `theta_base ± 0.15`) |
| `r_soft` in `route_feedback` | `0.25` → `0.80` | Under high receptivity (`>= 0.40`), `FAST_DISMISS` blames relevance (`y_rel=0.0`); under low receptivity (`< 0.40`), it blames timing (`y_rel=None`) |
| `interaction` | `'ENGAGED'` / `'SNOOZED'` / `'MUTED'` | Produces different `(y_rel, y_time)` split-head supervision labels |

---

### Eval 10: End-to-End `AyuEngine` Ingress (`core/engine.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys, time; sys.path.insert(0, 'src'); from brain.cognitive.core.engine import AyuEngine, Incoming, Identity; t0 = time.time(); out = AyuEngine().handle_incoming(Incoming(ev_id='m1', ts=t0, channel='user', identity=Identity('user','boss'), display_name='Boss', thread_id='t1', text='emergency server down!', features={'U':0.95,'I':0.9,'D':0.5,'N':0.8,'E':0.95}, stakes=0.95, bypass_accumulator=True), now=t0); print('kind=', out.kind, 'salience=', round(out.salience, 3))"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `p_spam` | `p_spam=0.9` with `Identity('ext', 'stranger')` | Routes to `QUARANTINE_CARD` / `QUARANTINE_DIGEST` |
| `bypass_accumulator` | `False` with low `features` (`U=0.2, I=0.2`) | Returns `ARCHIVED_ONLY` instead of `PROPOSED` |

---

## Part 2 — `src/brain/awareness/proactive` Evals

### Eval 11: All Proactive Hooks Health & Live Windows Telemetry (`hooks/__init__.py`, `hooks/hardware_hooks.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'src'); from brain.awareness.proactive.hooks import probe_all_hooks_health, read_live_hw_snapshot, read_active_window_profile; from brain.cognitive.arbitration.timing import veto_class; print('hooks:', probe_all_hooks_health()); print('veto:', veto_class(read_live_hw_snapshot()), '| category:', read_active_window_profile().get('category'))"
```
**What to test live on your PC:**
- Turn **Windows Do Not Disturb / Focus Assist ON** → `veto` changes from `NONE` to `HARD` (`dnd=True`).
- Join a **mic-active call** (Zoom/Meet/Discord) → `veto` becomes `HARD` (`call=True`).
- Switch active window (VS Code vs Chrome vs Notepad) → `category` changes (`DEVELOPMENT` / `BROWSING` / etc.).

---

### Eval 12: Situation & Flow-State Evaluation (`situation.py`, `adapter.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'src'); from brain.awareness.proactive.adapter import ProactiveAdapter; sit = ProactiveAdapter().evaluate_situation(); print('flow=', sit.flow_state.value, 'veto=', sit.veto_class, 'dnd=', sit.dnd, 'call=', sit.in_call, 'frustration=', round(sit.frustration_score, 3))"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `a.sync_voice_state(focus_mode=True)` | Call before `evaluate_situation()` | Forces `dnd=True`, `veto_class="HARD"` |
| `a.sync_voice_state(ai_speaking=True)` | Call before `evaluate_situation()` | Blocks new voice turns while AI is speaking |
| Rapidly switch apps before running | 6+ switches in 60s | Raises `frustration_score` toward empathy threshold (`>= 0.55`) |

---

### Eval 13: Affective State Engine & `CareStance` (`emotion.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys, time; sys.path.insert(0, 'src'); from brain.awareness.proactive.adapter import ProactiveAdapter; a = ProactiveAdapter(); sit = a.evaluate_situation(); aff = a.coordinator.emotion.update(sit, now=time.time()); print('stance=', aff.care_stance.value, 'valence=', round(aff.valence,2), 'stress=', round(aff.stress_load,2), 'warmth=', round(aff.social_warmth,2))"
```
**What to tweak to see different outputs:**
| Input / Impulse | Try Changing To | Effect on `CareStance` |
|---|---|---|
| `a.coordinator.emotion.register_emotional_impulse(stress_delta=0.6, valence_delta=-0.6)` | Call before `update()` | Shifts to `GENTLE_EMPATHY` |
| `sit.dnd = True` or `sit.in_call = True` | Enable DND / call | Shifts to `PROTECTIVE_SILENCE` |
| `a.coordinator.emotion.update(sit, has_critical_active=True)` | Pass `has_critical_active=True` | Shifts to `CALM_ANCHOR` |
| High frustration (`>= 0.52`) followed by low (`< 0.25`) | Simulate recovery | Shifts to `ENCOURAGING_PARTNER` |

---

### Eval 14: Pre-Speech Reasoner & Companion Phrasing (`reasoning.py`, `delivery/companion_phrasing.py`)
```powershell
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'src'); from brain.awareness.proactive.adapter import ProactiveAdapter; from brain.awareness.proactive.contracts import ProactivePOV, ModalityTier; a = ProactiveAdapter(); a.emit(pov=ProactivePOV.SYSTEM, event_type='EVAL_PING', title='Eval Check', message='Testing full proactive pipeline.', severity=0.85, urgency=0.85, requires_breakpoint=False, min_tier=ModalityTier.HUD_WHISPER, max_tier=ModalityTier.SOFT_VOICE_NUDGE); turns = a.tick(); print('turns=', len(turns), [(t.tier.name, t.display_title, t.spoken_prompt[:60]) for t in turns])"
```
**What to tweak to see different outputs:**
| Parameter | Try Changing To | Effect on Output |
|---|---|---|
| `severity`, `urgency` | `0.25, 0.25` vs `0.95, 0.95` | Low values hold/suppress or demote to `ORB_AURA_PULSE` / `HUD_WHISPER`; `>= 0.88` triggers `CALM_ANCHOR` + `URGENT_VOICE_INTERRUPT` (even during DND, unless `ABSOLUTE` screen-share/password) |
| `requires_breakpoint` | `True` (when actively typing) | Holds event in staging until a `TASK_BREAKPOINT` / idle gap occurs |
| `max_tier` | `ModalityTier.HUD_WHISPER` | Caps delivery to silent HUD card (never speaks aloud) |

---

### Eval 15: Interactive Cognitive TUI & Live Logs (`tui.py`)
Launches the live terminal UI for inspecting `UserKnobs`, uplift review cards, and `.ayu/logs/cognitive.jsonl`.
```powershell
.\.venv\Scripts\python.exe -m brain.cognitive.tui
```

---

## Part 3 — Full Automated Regression & Static Checks

```powershell
# Full pytest regression suite (95 tests)
.\.venv\Scripts\pytest.exe tests/test_human_brain_scenarios.py tests/test_proactive_awareness.py tests/test_pc_daemon.py tests/test_ayu_cognitive_integration.py tests/test_cognitive_wiring.py tests/test_cognitive_adapter_onnx.py tests/test_ayu_v41.py -v

# Typecheck
.\.venv\Scripts\pyrefly.exe check src/brain/cognitive src/brain/awareness/proactive src/core
```
