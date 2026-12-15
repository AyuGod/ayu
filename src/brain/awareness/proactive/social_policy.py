"""
src/brain/awareness/proactive/social_policy.py
═══════════════════════════════════════════════════════════════════════════════
Human-Like Social Intelligence, Silence Etiquette & Staging Batcher.

Reuses existing authoritative primitives:
  - `EscalationManager` / `NotificationChannel` (channel ladder + veto demotion)
  - `route_feedback` (y_rel vs y_time receptivity-conditioned split learning)
  - `DualController` (annoyance/miss threshold balance)

Adds:
  - Staging Buffer: holds non-emergency triggers while user is in DEEP_FLOW / call
    and releases them coherently when a TASK_BREAKPOINT / RETURNED_FROM_AWAY arrives.
  - Per-topic exponential anti-nagging cooldowns & seen-history deduplication.
  - Multi-item coalescing so AYU speaks 1 natural summary instead of spamming 3 alerts.
"""

from __future__ import annotations

import threading
import time

from brain.awareness.proactive.contracts import (
    ModalityTier,
    ProactiveEvent,
    SituationSnapshot,
    SocialDecision,
    UserFlowState,
)
from brain.awareness.proactive.hooks.cognitive_hooks import (
    DualController,
    EscalationManager,
    route_feedback,
)


class SocialPolicyEngine:
    """
    Decides *if*, *when*, and *how loudly* A.Y.U. should initiate interaction
    given a `ProactiveEvent` and the current `SituationSnapshot`.
    """

    def __init__(
        self,
        *,
        min_voice_gap_s: float | None = None,
        base_cooldown_s: float | None = None,
        max_staging_items: int = 24,
    ) -> None:
        self._lock = threading.RLock()
        try:
            from core.thresholds import get_threshold

            def_gap = float(get_threshold("proactive_social", "min_voice_gap_s", 45.0))
            def_cd = float(get_threshold("proactive_social", "base_cooldown_s", 300.0))
        except Exception:
            def_gap, def_cd = 45.0, 300.0
        self.min_voice_gap_s = def_gap if min_voice_gap_s is None else float(min_voice_gap_s)
        self.base_cooldown_s = def_cd if base_cooldown_s is None else float(base_cooldown_s)
        self.max_staging_items = max_staging_items

        self.escalation = EscalationManager()
        self.dual = DualController()

        self._staging: dict[str, ProactiveEvent] = {}
        self._cooldown_until: dict[str, float] = {}
        self._dismiss_streak: dict[str, int] = {}
        self._dispatch_count: dict[str, int] = {}
        self._delivered_hashes: dict[str, float] = {}
        self._last_voice_turn_ts: float = 0.0
        self._consecutive_ignores: int = 0

    def record_user_engagement(self, engaged: bool) -> None:
        """Track user reciprocity: 2+ consecutive ignores softly demote voice nudges."""
        with self._lock:
            if engaged:
                self._consecutive_ignores = 0
            else:
                self._consecutive_ignores += 1

    # ── Ingestion & Cooldowns ────────────────────────────────────────────────

    def _is_cooling_down(self, key: str, now: float) -> bool:
        exp = self._cooldown_until.get(key, 0.0)
        return now < exp

    def _apply_cooldown(self, key: str, now: float, *, multiplier: float = 1.0) -> None:
        streak = self._dismiss_streak.get(key, 0)
        # Back off progressively on repeated unacted dispatches as well as explicit dismissals
        passive_repeats = max(0, self._dispatch_count.get(key, 0) - 1)
        effective_streak = max(streak, passive_repeats)
        # Exponential backoff: 1x (5m), 2x (10m), 4x (20m), capped at 8x (40m)
        backoff = min(8.0, float(2 ** min(effective_streak, 3)))
        self._cooldown_until[key] = now + (self.base_cooldown_s * backoff * multiplier)

    def export_state(self, now: float | None = None) -> dict[str, object]:
        """Serialize unexpired cooldowns and dispatch counts for restart durability."""
        curr = time.time() if now is None else now
        with self._lock:
            active_cd = {k: round(v, 3) for k, v in self._cooldown_until.items() if v > curr}
            counts = {k: int(v) for k, v in self._dispatch_count.items() if k in active_cd}
            return {"cooldown_until": active_cd, "dispatch_count": counts}

    def load_state(self, data: object, now: float | None = None) -> None:
        """Restore unexpired topic cooldowns from persisted proactive state."""
        if not isinstance(data, dict):
            return
        curr = time.time() if now is None else now
        cd_raw = data.get("cooldown_until")
        cnt_raw = data.get("dispatch_count")
        with self._lock:
            if isinstance(cd_raw, dict):
                for k, v in cd_raw.items():
                    try:
                        ts = float(v)
                        if ts > curr:
                            self._cooldown_until[str(k)] = ts
                    except (TypeError, ValueError):
                        pass
            if isinstance(cnt_raw, dict):
                for k, v in cnt_raw.items():
                    try:
                        self._dispatch_count[str(k)] = int(v)
                    except (TypeError, ValueError):
                        pass

    def stage_event(self, event: ProactiveEvent, now: float | None = None) -> bool:
        """Accept a candidate event into staging if not expired or on cooldown."""
        curr = time.time() if now is None else now
        if event.is_expired(curr):
            return False
        with self._lock:
            if self._is_cooling_down(event.dedup_key, curr) and event.severity < 0.90:
                return False
            existing = self._staging.get(event.dedup_key)
            if existing is not None:
                # Keep whichever carries higher urgency/severity
                if event.decayed_priority(curr) <= existing.decayed_priority(curr):
                    return False
            self._staging[event.dedup_key] = event
            # Evict lowest-priority expired or stale entries if over cap
            if len(self._staging) > self.max_staging_items:
                ordered = sorted(
                    self._staging.items(),
                    key=lambda kv: kv[1].decayed_priority(curr),
                    reverse=True,
                )
                self._staging = dict(ordered[: self.max_staging_items])
            return True

    def record_user_feedback(
        self,
        dedup_key: str,
        interaction: str,
        r_soft_at_delivery: float,
    ) -> None:
        """
        Update timing/relevance feedback using cognitive `route_feedback`
        and increase per-topic backoff if dismissed/muted.
        """
        lbl = route_feedback(interaction.upper().strip(), r_soft_at_delivery)
        with self._lock:
            now = time.time()
            norm = interaction.upper().strip()
            if norm in ("DISMISS_FAST", "DISMISS_DWELL", "MUTED", "SNOOZED"):
                self._dismiss_streak[dedup_key] = self._dismiss_streak.get(dedup_key, 0) + 1
                self._apply_cooldown(dedup_key, now, multiplier=2.0 if norm == "MUTED" else 1.0)
                self.dual.observe_annoy(True)
            elif norm in ("ACTED", "DWELL_KEPT"):
                self._dismiss_streak[dedup_key] = 0
                self._dispatch_count[dedup_key] = 0
                self.dual.observe_annoy(False)
            if lbl.y_time == 0.0:
                self.dual.observe_annoy(True)

    # ── Tier & Timing Selection ──────────────────────────────────────────────

    def _effective_voice_permitted(
        self,
        sit: SituationSnapshot,
        now: float,
        *,
        is_critical: bool = False,
        event_type: str = "",
    ) -> bool:
        try:
            from core.guardrails import evaluate_voice_guardrail

            allowed, _reason = evaluate_voice_guardrail(
                sit,
                is_critical=is_critical,
                event_type=event_type,
                allow_deep_flow=True,
            )
            if not allowed:
                return False
        except Exception:
            if sit.ai_speaking or sit.flow_state == UserFlowState.AWAY or sit.veto_class == "ABSOLUTE":
                return False
            if is_critical:
                return sit.flow_state != UserFlowState.SPEAKING_OR_LISTENING
            if sit.veto_class != "NONE" or sit.focus_mode:
                return False
            if sit.flow_state in (UserFlowState.HARD_VETO, UserFlowState.SPEAKING_OR_LISTENING):
                return False
            if sit.frustration_score >= 0.55 and event_type != "CONTEXT_THRASH_EMPATHY":
                return False

        if not is_critical and (now - self._last_voice_turn_ts) < self.min_voice_gap_s:
            return False
        return True

    def _select_tier(
        self,
        event: ProactiveEvent,
        sit: SituationSnapshot,
        now: float,
    ) -> ModalityTier:
        score = event.decayed_priority(now)
        critical = event.severity >= 0.85
        voice_ok = self._effective_voice_permitted(
            sit,
            now,
            is_critical=critical,
            event_type=event.event_type,
        )

        # Use authoritative EscalationManager for baseline channel
        ch = self.escalation.select_initial_channel(
            priority=score,
            stakes=event.severity,
            is_critical=critical,
            voice_permitted=voice_ok,
            receptivity=sit.intervenability,
        )
        mapping = {
            "AURA_PULSE": ModalityTier.ORB_AURA_PULSE,
            "HUD_NOTICE": ModalityTier.HUD_WHISPER,
            "VOICE_INTERRUPT": ModalityTier.SOFT_VOICE_NUDGE,
            "CRITICAL_ALERT": ModalityTier.URGENT_VOICE_INTERRUPT,
        }
        tier = mapping.get(ch.value, ModalityTier.HUD_WHISPER)
        tier = ModalityTier(max(int(event.min_tier), int(tier)))

        try:
            from core.thresholds import get_threshold

            active_min_score = float(get_threshold("proactive_social", "active_task_voice_min_score", 0.45))
        except Exception:
            active_min_score = 0.45

        try:
            from core.settings import get_setting

            speak_in_deep_flow = bool(get_setting("proactive", "speak_in_deep_flow", False))
            speak_in_hard_veto = bool(get_setting("proactive", "speak_in_hard_veto", False))
            speak_in_absolute_veto = bool(get_setting("proactive", "speak_in_absolute_veto", False))
        except Exception:
            speak_in_deep_flow = False
            speak_in_hard_veto = False
            speak_in_absolute_veto = False

        # Voice-first breakpoint promotion: prefer SOFT_VOICE_NUDGE over unseen HUD_WHISPER
        is_return_opening = bool(getattr(sit, "just_returned_from_hold", False))
        if (
            voice_ok
            and tier == ModalityTier.HUD_WHISPER
            and event.max_tier >= ModalityTier.SOFT_VOICE_NUDGE
            and (
                sit.flow_state in (
                    UserFlowState.TASK_BREAKPOINT,
                    UserFlowState.IDLE_PRESENT,
                    UserFlowState.RETURNED_FROM_AWAY,
                )
                or (is_return_opening and sit.flow_state == UserFlowState.ACTIVE_TASK)
                or (sit.flow_state == UserFlowState.ACTIVE_TASK and score >= active_min_score)
                or (sit.flow_state == UserFlowState.DEEP_FLOW and speak_in_deep_flow)
                or (sit.flow_state == UserFlowState.HARD_VETO and (speak_in_hard_veto or speak_in_absolute_veto))
            )
        ):
            tier = ModalityTier.SOFT_VOICE_NUDGE

        # Social etiquette guards:
        # 1. Never interrupt DEEP_FLOW with voice unless critical (or speak_in_deep_flow enabled)
        if (
            tier >= ModalityTier.SOFT_VOICE_NUDGE
            and sit.flow_state == UserFlowState.DEEP_FLOW
            and not critical
            and not speak_in_deep_flow
        ):
            tier = ModalityTier.HUD_WHISPER if event.severity >= 0.50 else ModalityTier.ORB_AURA_PULSE

        # 2. Enforce event's own min/max modality bounds
        tier = ModalityTier(max(int(event.min_tier), min(int(event.max_tier), int(tier))))

        # 3. Voice veto always strictly demotes spoken tiers
        if tier >= ModalityTier.SOFT_VOICE_NUDGE and not voice_ok:
            if sit.veto_class == "ABSOLUTE":
                tier = ModalityTier.ORB_AURA_PULSE
            else:
                tier = ModalityTier.HUD_WHISPER

        # 4. Social reciprocity backoff: after 2+ consecutive ignored nudges, stay ambient
        if (
            self._consecutive_ignores >= 2
            and not critical
            and tier >= ModalityTier.SOFT_VOICE_NUDGE
        ):
            tier = ModalityTier.HUD_WHISPER
        return tier

    # ── Batch Decision Loop ──────────────────────────────────────────────────

    def evaluate_staging(
        self,
        sit: SituationSnapshot,
        now: float | None = None,
        *,
        auto_commit: bool = True,
    ) -> list[SocialDecision]:
        """
        Evaluate staged events against `sit` and return social decisions
        (coalescing compatible events during golden openings).
        When `auto_commit=False`, callers must invoke `commit_decision` or
        `defer_decision` after downstream reasoning (e.g. `PreSpeechReasoner`).
        """
        curr = time.time() if now is None else now
        with self._lock:
            is_held_away = bool(getattr(sit, "unresponsive_hold", False)) or sit.flow_state == UserFlowState.AWAY
            if is_held_away:
                # Pause TTL decay while user is away/unresponsive so held items survive the break
                for ev in self._staging.values():
                    needed_ttl = (curr - ev.created_at) + 300.0
                    if ev.ttl_s < needed_ttl:
                        ev.ttl_s = needed_ttl

            # Drop expired items first
            expired_keys = [k for k, ev in self._staging.items() if ev.is_expired(curr)]
            for k in expired_keys:
                self._staging.pop(k, None)

            if not self._staging:
                return []

            candidates = sorted(
                self._staging.values(),
                key=lambda ev: ev.decayed_priority(curr),
                reverse=True,
            )

            decisions: list[SocialDecision] = []
            voice_batch: list[ProactiveEvent] = []
            voice_tiers: list[ModalityTier] = []
            hud_batch: list[ProactiveEvent] = []
            theta = max(0.32, self.dual.theta_eff() * 0.75)

            for ev in candidates:
                score = ev.decayed_priority(curr)
                critical = ev.severity >= 0.85
                ultra_critical = ev.severity >= 0.90 or ev.event_type == "INCOMING_CALL"

                # 1-minute unresponsive hold (keyboard/mouse/voice idle): hold all speeches
                # except incoming calls / >=0.90 emergencies until the user returns.
                if is_held_away and not ultra_critical:
                    continue

                # Explicit OS DND or ABSOLUTE privacy lock holds ALL non-critical items in staging
                # unless `proactive.speak_in_absolute_veto` is enabled.
                try:
                    from core.settings import get_setting

                    allow_abs_speak = bool(get_setting("proactive", "speak_in_absolute_veto", False))
                except Exception:
                    allow_abs_speak = False
                if not critical and not allow_abs_speak and (sit.dnd or sit.veto_class == "ABSOLUTE"):
                    continue

                is_return_opening = bool(getattr(sit, "just_returned_from_hold", False))
                # Respect Bellman timing DEFER for non-critical, lower-urgency items outside breakpoints
                if (
                    not critical
                    and not is_return_opening
                    and ev.urgency < 0.70
                    and sit.timing_action == "DEFER"
                    and sit.flow_state not in (
                        UserFlowState.TASK_BREAKPOINT,
                        UserFlowState.RETURNED_FROM_AWAY,
                        UserFlowState.IDLE_PRESENT,
                    )
                ):
                    continue

                # If event asks for a breakpoint and user is currently mid-work/deep-work, hold it
                if (
                    ev.requires_breakpoint
                    and not critical
                    and not (is_return_opening and sit.flow_state == UserFlowState.ACTIVE_TASK)
                    and sit.flow_state in (
                        UserFlowState.HARD_VETO,
                        UserFlowState.SPEAKING_OR_LISTENING,
                        UserFlowState.DEEP_FLOW,
                        UserFlowState.ACTIVE_TASK,
                    )
                ):
                    continue

                # If below dynamic DualController threshold and user isn't at an opening, hold or pulse
                if score < theta and not is_return_opening and sit.flow_state not in (
                    UserFlowState.TASK_BREAKPOINT,
                    UserFlowState.RETURNED_FROM_AWAY,
                    UserFlowState.IDLE_PRESENT,
                ):
                    continue

                tier = self._select_tier(ev, sit, curr)
                if tier >= ModalityTier.SOFT_VOICE_NUDGE:
                    if ev.allow_coalesce and not critical:
                        voice_batch.append(ev)
                        voice_tiers.append(tier)
                    else:
                        dec = SocialDecision(
                            action="DELIVER",
                            tier=tier,
                            events=[ev],
                            reason=f"Immediate {tier.name} during {sit.flow_state.value}",
                            coalesced=False,
                            score=score,
                        )
                        decisions.append(dec)
                        if auto_commit:
                            self._mark_dispatched(ev, tier, curr)
                elif tier == ModalityTier.HUD_WHISPER:
                    hud_batch.append(ev)
                elif tier == ModalityTier.ORB_AURA_PULSE:
                    dec = SocialDecision(
                        action="DELIVER",
                        tier=ModalityTier.ORB_AURA_PULSE,
                        events=[ev],
                        reason="Subtle visual cue",
                        coalesced=False,
                        score=score,
                    )
                    decisions.append(dec)
                    if auto_commit:
                        self._mark_dispatched(ev, ModalityTier.ORB_AURA_PULSE, curr)
                else:
                    self._mark_dispatched(ev, ModalityTier.SILENT_RECORD, curr)

            # Coalesce compatible items into ONE human companion turn (max 3 items):
            # When voice is already firing at a breakpoint, fold coalescable HUD items into it
            # instead of emitting separate simultaneous HUD + Voice turns.
            is_return_seq = bool(getattr(sit, "just_returned_from_hold", False)) or (
                sit.flow_state == UserFlowState.RETURNED_FROM_AWAY
            )
            if voice_batch and is_return_seq:
                try:
                    from core.thresholds import get_threshold

                    max_seq = int(get_threshold("proactive_social", "max_return_sequence", 5))
                except Exception:
                    max_seq = 5
                max_seq = max(1, max_seq)
                paired = list(zip(voice_batch, voice_tiers))
                paired.sort(
                    key=lambda pair: (
                        1 if pair[0].event_type == "USER_RETURNED_PRESENCE" else 0,
                        pair[0].decayed_priority(curr),
                    ),
                    reverse=True,
                )
                for ev, ev_tier in paired[:max_seq]:
                    dec = SocialDecision(
                        action="DELIVER",
                        tier=ev_tier,
                        events=[ev],
                        reason=f"Sequential return item at {sit.flow_state.value}",
                        coalesced=False,
                        score=ev.decayed_priority(curr),
                        metadata={"sequential_drain": True},
                    )
                    decisions.append(dec)
                    if auto_commit:
                        self._mark_dispatched(ev, ev_tier, curr)
                for ev, _ in paired[max_seq:]:
                    hud_batch.append(ev)
            elif voice_batch:
                remaining_slots = max(0, 3 - len(voice_batch))
                if remaining_slots > 0 and hud_batch:
                    foldable = [e for e in hud_batch if e.allow_coalesce][:remaining_slots]
                    if foldable:
                        fold_ids = {id(e) for e in foldable}
                        voice_batch.extend(foldable)
                        hud_batch = [e for e in hud_batch if id(e) not in fold_ids]

                batch = voice_batch[:3]
                batch_tier = max(voice_tiers[:3], default=ModalityTier.SOFT_VOICE_NUDGE)
                dec = SocialDecision(
                    action="DELIVER",
                    tier=batch_tier,
                    events=batch,
                    reason=f"Coalesced {len(batch)} items at {sit.flow_state.value}",
                    coalesced=len(batch) > 1,
                    score=max(e.decayed_priority(curr) for e in batch),
                )
                decisions.append(dec)
                if auto_commit:
                    for ev in batch:
                        self._mark_dispatched(ev, batch_tier, curr)

            # Coalesce HUD whispers (max 3 items)
            if hud_batch:
                batch = hud_batch[:3]
                dec = SocialDecision(
                    action="DELIVER",
                    tier=ModalityTier.HUD_WHISPER,
                    events=batch,
                    reason=f"Non-intrusive HUD notice ({sit.flow_state.value})",
                    coalesced=len(batch) > 1,
                    score=max(e.decayed_priority(curr) for e in batch),
                )
                decisions.append(dec)
                if auto_commit:
                    for ev in batch:
                        self._mark_dispatched(ev, ModalityTier.HUD_WHISPER, curr)

            return decisions

    def commit_decision(
        self,
        decision: SocialDecision,
        *,
        final_tier: ModalityTier | None = None,
        now: float | None = None,
    ) -> None:
        """Finalize staging removal, cooldowns, and voice-gap timestamp after reasoning."""
        curr = time.time() if now is None else now
        tier = decision.tier if final_tier is None else final_tier
        with self._lock:
            for ev in decision.events:
                self._mark_dispatched(ev, tier, curr)

    def defer_decision(self, decision: SocialDecision) -> None:
        """Keep events staged without burning cooldowns when suppressed by PreSpeechReasoner."""
        with self._lock:
            for ev in decision.events:
                if ev.dedup_key not in self._staging:
                    self._staging[ev.dedup_key] = ev

    def _mark_dispatched(self, ev: ProactiveEvent, tier: ModalityTier, now: float) -> None:
        self._staging.pop(ev.dedup_key, None)
        self._dispatch_count[ev.dedup_key] = self._dispatch_count.get(ev.dedup_key, 0) + 1
        self._apply_cooldown(ev.dedup_key, now)
        self._delivered_hashes[ev.dedup_key] = now
        if tier >= ModalityTier.SOFT_VOICE_NUDGE:
            self._last_voice_turn_ts = now

    def get_staging_count(self) -> int:
        with self._lock:
            return len(self._staging)


__all__ = ["SocialPolicyEngine"]
