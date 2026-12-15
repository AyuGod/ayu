"""
src/speech/filters/__init__.py
═══════════════════════════════════════════════════════════════════════════════
Unified 5-Pillar Addressee Detection & Attention Gating System for A.Y.U.

V2 — Multi-Voice ID, Adaptive Learning, Input Monitoring, Auto-Calibration.

Pillars:
1. Speaker Biometrics (SpeakerVerifier) -> Multi-voice enrollment & filtering
2. Content-Based Intent (AdaptiveIntentClassifier) -> Self-tuning from telemetry
3. Soft Cues Weighting (SoftCuesEngine) -> Dynamic context probability modifiers
4. Cheap Confirmation Arbiter (ConfirmationArbiter) -> Three-way decision boundary
5. Telemetry & Calibration (AddresseeTelemetry) -> FAR/FRR + auto-threshold tuning
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from .confirmation_arbiter import ArbiterDecisionType, ArbiterResult, ConfirmationArbiter
from .dynamic_model import _STOPWORDS, tokenize_words
from .intent_classifier import (
    AdaptiveIntentClassifier,
    ContentIntentClassifier,
    IntentClassificationResult,
)
from .nn import AddresseeModel, AddresseeRuntime, TurnTelemetryLogger
from .semantic_intent import SemanticAddresseeEngine, SemanticIntentScore
from .soft_cues import _ASSISTANT_NAMES, SoftCuesEngine, SoftCuesEvaluation
from .speaker_verifier import SpeakerVerifier
from .telemetry import AddresseeTelemetry

logger = logging.getLogger("AYU.Speech.Filters")

_NEGATIVE_BARGE_PHRASES: tuple[str, ...] = (
    "wasn't talking to you",
    "wasnt talking to you",
    "not talking to you",
    "talking to someone else",
    "not you",
    "ignore that",
    "shut up",
    "stop talking",
    "chup",
)


class SpeechAddresseePipeline:
    """
    Unified Orchestrator coordinating all 5 addressee filtering pillars.
    V2: Multi-voice ID, adaptive learning, input monitoring, auto-calibration.
    """

    def __init__(
        self,
        voiceprint_path: str | Path | None = None,
        telemetry_path: str | Path | None = None,
        lease_duration: float = 18.0,
        high_threshold: float = 0.75,
        low_threshold: float = 0.45,
        speaker_threshold: float = 0.55,
        onnx_model_path: str | Path | None = None,
        adaptive_learning: bool = True,
        semantic_mode: bool = True,
    ):
        self.speaker_verifier = SpeakerVerifier(
            profiles_dir=Path(voiceprint_path) if voiceprint_path else None,
            threshold=speaker_threshold,
            onnx_model_path=Path(onnx_model_path) if onnx_model_path else None,
        )

        self.telemetry = AddresseeTelemetry(
            log_path=Path(telemetry_path) if telemetry_path else None
        )
        tel_dir = self.telemetry.log_path.parent
        sem_head = tel_dir / "semantic_head.json"
        sem_mem = tel_dir / "semantic_memory.npz"
        weights_file = (tel_dir / "learned_weights.json") if telemetry_path else None

        # Use adaptive semantic classifier when enabled, with heuristic fallback
        if adaptive_learning:
            self.intent_classifier: ContentIntentClassifier = AdaptiveIntentClassifier(
                weights_path=weights_file,
                semantic_mode=semantic_mode,
                semantic_head_path=sem_head,
                semantic_memory_path=sem_mem,
            )
        else:
            self.intent_classifier = ContentIntentClassifier(
                semantic_mode=semantic_mode,
                semantic_head_path=sem_head,
                semantic_memory_path=sem_mem,
            )

        self.soft_cues = SoftCuesEngine(lease_duration_seconds=lease_duration)
        self.arbiter = ConfirmationArbiter(
            high_threshold=high_threshold,
            low_threshold=low_threshold,
        )

        # Input monitor (lazy-initialized via start_input_monitor)
        self._input_monitor = None

        # Persistence & closed-loop auto-calibration state
        self._thresholds_path = tel_dir / "arbiter_thresholds.json"
        self._cal_lock = threading.Lock()
        self._auto_calibrating = False
        self._feedback_since_calibration = 0
        self._last_suppressed_turn: dict[str, Any] | None = None
        self._last_responded_turn: dict[str, Any] | None = None

        self._load_persisted_thresholds()
        self._replay_labeled_events_to_dynamic_model()

        # Step-2 / Step-8 Gate-2 NN shadow & telemetry runtime
        self._nn_session_id = f"sess_{int(time.time())}"
        self._nn_proto_seeded = False
        try:
            from core.settings import get_setting

            save_nn_audio = bool(get_setting("speech_filters", "nn_telemetry_save_audio", True))
            max_nn_clips = int(get_setting("speech_filters", "nn_telemetry_max_clips", 500))
        except Exception:
            save_nn_audio = True
            max_nn_clips = 500
        self.nn_telemetry = TurnTelemetryLogger(
            log_path=str(tel_dir / "nn_turns.jsonl"),
            clips_dir=str(tel_dir / "clips"),
            save_audio=save_nn_audio,
            max_clips=max_nn_clips,
        )
        nn_model_path = tel_dir / "addressee_model.npz"
        nn_model = None
        nn_mode = "log_only"
        if nn_model_path.is_file():
            try:
                nn_model = AddresseeModel.load(str(nn_model_path))
                nn_mode = "shadow"
                logger.info("Loaded Gate-2 AddresseeModel (%s) in shadow mode.", nn_model_path)
            except Exception as nn_err:
                logger.warning("Could not load %s (%s); running Gate-2 in log_only mode.", nn_model_path, nn_err)
        self.nn_runtime = AddresseeRuntime(
            model=nn_model,
            mode=nn_mode,
            telemetry=self.nn_telemetry,
        )

        sem = getattr(self.intent_classifier, "semantic_engine", None)
        if sem is not None:
            threading.Thread(
                target=sem.warm_up,
                name="AYU-SemanticWarmup",
                daemon=True,
            ).start()

    def evaluate(
        self,
        samples: np.ndarray | bytes | None = None,
        transcript: str = "",
        context: dict[str, Any] | None = None,
        sample_rate: int = 16000,
        wake_word_detected: bool = False,
        vad_confirmed: bool = True,
    ) -> ArbiterResult:
        """
        Processes an incoming speech turn through the full 5-pillar fusion pipeline.

        Returns:
            ArbiterResult with decision (RESPOND, OFFER_CONFIRMATION, SILENCE),
            matched_voice_id, and telemetry payload.
        """
        biometric_enabled = True
        try:
            from core.settings import get_setting

            biometric_enabled = bool(get_setting("speech_filters", "speaker_verification_enabled", True))
        except Exception:
            pass

        # Fast Gate 0A: Explicit Wake Word ('Hey Jarvis' / 'A.Y.U')
        # Gate 1 (Speaker Verification) is a hard veto even on wake word when enrolled.
        if wake_word_detected:
            matched_voice: str | None = None
            if biometric_enabled and self.speaker_verifier.is_enrolled:
                if samples is None or len(samples) < 400:
                    return ArbiterResult(
                        decision=ArbiterDecisionType.SILENCE,
                        final_confidence=0.0,
                        emit_audio=False,
                        trigger_visual_pulse=False,
                        suggested_prompt=None,
                        explanation="Suppressed: Wake word rejected (missing or insufficient audio for Gate 1).",
                        telemetry_payload={
                            "reason": "SPEAKER_MISMATCH",
                            "transcript": transcript,
                            "is_enrolled": True,
                        },
                    )
                is_wake_match, wake_sim, matched_voice = self.speaker_verifier.verify_speaker(
                    samples, sample_rate=sample_rate
                )
                if not is_wake_match:
                    return ArbiterResult(
                        decision=ArbiterDecisionType.SILENCE,
                        final_confidence=0.0,
                        emit_audio=False,
                        trigger_visual_pulse=False,
                        suggested_prompt=None,
                        explanation=f"Suppressed: Wake word spoken by non-owner (similarity={wake_sim:.2f}).",
                        telemetry_payload={
                            "reason": "SPEAKER_MISMATCH",
                            "speaker_similarity": wake_sim,
                            "transcript": transcript,
                            "is_enrolled": True,
                        },
                    )
            self.soft_cues.record_system_action()
            return ArbiterResult(
                decision=ArbiterDecisionType.RESPOND,
                final_confidence=1.0,
                emit_audio=True,
                trigger_visual_pulse=False,
                suggested_prompt=None,
                explanation="Direct wake word detected: immediate response authorized.",
                telemetry_payload={
                    "reason": "WAKE_WORD_DETECTED",
                    "transcript": transcript,
                    "matched_voice_id": matched_voice,
                },
            )

        # Fast Gate 0B: Neural VAD Silence/Mechanical Noise Shield
        if not vad_confirmed:
            return ArbiterResult(
                decision=ArbiterDecisionType.SILENCE,
                final_confidence=0.0,
                emit_audio=False,
                trigger_visual_pulse=False,
                suggested_prompt=None,
                explanation="Suppressed: Neural VAD classified audio as non-vocal ambient noise.",
                telemetry_payload={"reason": "VAD_REJECTED", "transcript": transcript},
            )

        # Pillar 2: Soft Cues Weighting
        soft_eval = self.soft_cues.evaluate(transcript, context=context)

        # Pillar 1: Speaker Biometric Verification (Multi-Voice + BG Contamination Check)
        matched_voice_id: str | None = None
        best_candidate_voice_id: str | None = None
        sv_details: dict[str, Any] = {}
        bg_voice_detected = False
        bg_voice_details: dict[str, Any] = {}
        is_enrolled = bool(biometric_enabled and self.speaker_verifier.is_enrolled)
        if is_enrolled:
            if samples is not None and len(samples) >= 400:
                is_match, similarity, matched_voice_id = self.speaker_verifier.verify_speaker(
                    samples, sample_rate=sample_rate
                )
                sv_details = (
                    self.speaker_verifier.get_last_verification_details()
                    if hasattr(self.speaker_verifier, "get_last_verification_details")
                    else {}
                )
                best_candidate_voice_id = sv_details.get("best_candidate_voice_id") or matched_voice_id
                if is_match and matched_voice_id and hasattr(self.speaker_verifier, "analyze_speaker_purity"):
                    bg_voice_detected, bg_voice_details = self.speaker_verifier.analyze_speaker_purity(
                        samples, voice_id=matched_voice_id, sample_rate=sample_rate
                    )
            else:
                # Voices are enrolled: missing or insufficient audio cannot verify identity (fail closed)
                is_match, similarity, matched_voice_id = False, 0.0, None
        else:
            # Open/Unenrolled mode: all voices pass
            is_match, similarity, matched_voice_id = True, 1.0, None

        # Pillar 3: Content-Based Intent Classification
        intent_res = self.intent_classifier.classify_intent(
            transcript=transcript,
            has_active_task_lease=soft_eval.lease_active,
            recent_turns=(context or {}).get("recent_turns"),
        )

        # Pillar 4: Three-Way Confirmation Arbiter
        dynamic_th = self.speaker_verifier.get_voice_threshold(matched_voice_id or best_candidate_voice_id)
        metadata = {
            "intent_type": intent_res.intent_type,
            "actionability": intent_res.actionability,
            "peer_penalty": intent_res.peer_penalty,
            "third_person_directed": getattr(intent_res, "third_person_directed", False),
            "is_device_directed": intent_res.is_device_directed,
            "name_detected": soft_eval.name_detected,
            "soft_cues_details": soft_eval.details,
            "lease_active": soft_eval.lease_active,
            "matched_voice_id": matched_voice_id,
            "best_candidate_voice_id": best_candidate_voice_id,
            "bg_voice_detected": bg_voice_detected,
            "bg_voice_details": bg_voice_details,
            "dynamic_threshold": dynamic_th,
            "speaker_z": sv_details.get("speaker_z"),
            "p_owner": sv_details.get("p_owner"),
            "snr_db": sv_details.get("snr_db"),
            "voiced_duration_s": sv_details.get("voiced_duration_s"),
            "is_enrolled": is_enrolled,
            **(context or {}),
        }

        result = self.arbiter.arbitrate(
            intent_score=intent_res.score,
            speaker_similarity=similarity,
            soft_adjustment=soft_eval.net_adjustment,
            transcript=transcript,
            is_speaker_verified=is_match,
            is_enrolled=is_enrolled,
            dynamic_threshold=dynamic_th,
            metadata=metadata,
        )

        # Pillar 5: Real-World Telemetry Logging
        event_id = self.telemetry.log_event(
            transcript=transcript,
            decision=result.decision.value,
            confidence=result.final_confidence,
            speaker_similarity=similarity,
            intent_score=intent_res.score,
            soft_adjustment=soft_eval.net_adjustment,
            matched_voice_id=matched_voice_id,
            metadata=result.telemetry_payload,
        )
        result.telemetry_payload["event_id"] = event_id
        result.telemetry_payload["matched_voice_id"] = matched_voice_id
        result.telemetry_payload["best_candidate_voice_id"] = best_candidate_voice_id
        result.telemetry_payload["bg_voice_detected"] = bg_voice_detected

        # Store third-person voices & user-to-third-person speech in .logs with timestamps
        if result.decision != ArbiterDecisionType.RESPOND and (
            (transcript or "").strip() or similarity > 0.0
        ):
            reason = str(result.telemetry_payload.get("reason", ""))
            if reason == "SPEAKER_MISMATCH":
                ambient_cat = "unregistered_speaker"
            elif reason == "BG_VOICE_CONTAMINATION" or bg_voice_detected:
                ambient_cat = "bg_voice_contaminated"
            elif reason == "PEER_VOCATIVE" or getattr(intent_res, "third_person_directed", False):
                ambient_cat = "user_to_third_person"
            else:
                ambient_cat = "third_person_or_ambient"

            self.telemetry.log_ambient_speech(
                event_id=event_id,
                category=ambient_cat,
                transcript=transcript,
                decision=result.decision.value,
                speaker_verified=is_match,
                matched_voice_id=matched_voice_id,
                best_candidate_voice_id=best_candidate_voice_id,
                speaker_similarity=similarity,
                bg_voice_detected=bg_voice_detected,
                intent_type=intent_res.intent_type,
                reason=reason or result.decision.value,
                recent_turns=(context or {}).get("recent_turns"),
            )

        # Implicit Feedback Detectors (Zero User Effort)
        self._detect_implicit_feedback(
            event_id=event_id,
            transcript=transcript,
            decision=result.decision,
            name_detected=soft_eval.name_detected,
            wake_word_detected=wake_word_detected,
        )

        # Auto-extend attention lease on RESPOND decisions
        if result.decision == ArbiterDecisionType.RESPOND:
            self.soft_cues.record_system_action()

        # Step-2 / Step-8 Gate-2 NN shadow/telemetry logging (never alters live decision)
        self._record_nn_shadow_turn(
            gate1_passed=bool(is_match),
            samples=samples,
            sample_rate=sample_rate,
            transcript=transcript,
            intent_score=float(intent_res.score),
            peer_penalty=float(intent_res.peer_penalty),
            sv_details=sv_details,
            soft_eval=soft_eval,
            old_decision=result.decision.value,
            wake_word=wake_word_detected,
            telemetry_payload=result.telemetry_payload,
        )

        return result

    def _record_nn_shadow_turn(
        self,
        *,
        gate1_passed: bool,
        samples: np.ndarray | bytes | None,
        sample_rate: int,
        transcript: str,
        intent_score: float,
        peer_penalty: float,
        sv_details: dict[str, Any],
        soft_eval: SoftCuesEvaluation,
        old_decision: str,
        wake_word: bool,
        telemetry_payload: dict[str, Any],
    ) -> None:
        """Logs 22 features, E5 embedding, last 3 turns, and WAV clip via nn.py without altering live behavior."""
        try:
            e5_emb: np.ndarray | None = None
            sem = getattr(self.intent_classifier, "semantic_engine", None)
            embedder = getattr(sem, "_embedder", getattr(sem, "embedder", sem)) if sem is not None else None
            sem_to_ai = intent_score
            if embedder is not None and getattr(embedder, "is_available", False):
                if not self._nn_proto_seeded and hasattr(embedder, "embed_batch"):
                    try:
                        from .semantic_intent import _SEED_AI_PROTOTYPES
                        proto_mat = embedder.embed_batch(_SEED_AI_PROTOTYPES[:12], prefix="query: ")
                        if proto_mat is not None and len(proto_mat) > 0:
                            self.nn_runtime.text_extractor.set_command_prototypes(proto_mat)
                            self._nn_proto_seeded = True
                    except Exception:
                        pass
                if (transcript or "").strip() and hasattr(embedder, "embed"):
                    e5_emb = embedder.embed(transcript, prefix="query: ")

            audio_arr: np.ndarray | None = None
            if samples is not None and len(samples) > 0:
                audio_arr = self.speaker_verifier._audio_to_array(samples)
            utt_dur = float(
                sv_details.get("voiced_duration_s")
                or (len(audio_arr) / float(max(1, sample_rate)) if audio_arr is not None else 0.0)
            )
            speaker_z = float(sv_details.get("speaker_z") or 0.0)

            feats = self.nn_runtime.build_features(
                transcript=transcript,
                utt_duration_s=utt_dur,
                intent_score=intent_score,
                semantic_to_ai_prob=sem_to_ai,
                peer_penalty=peer_penalty,
                speaker_z=speaker_z,
                keyboard_active=1.0 if soft_eval.workstation_active else 0.0,
                gaze_facing=0.0,
                gaze_known=0.0,
                audio=audio_arr,
                sr=sample_rate,
                embedding=e5_emb,
                wake_word=wake_word,
            )
            nn_out = self.nn_runtime.evaluate_turn(
                gate1_passed=gate1_passed,
                features=feats,
                transcript=transcript,
                audio=audio_arr,
                sr=sample_rate,
                embedding=e5_emb,
                wake_word=wake_word,
                old_arbiter_decision=old_decision,
                session_id=self._nn_session_id,
            )
            telemetry_payload["nn_shadow"] = nn_out
        except Exception as exc:
            logger.debug("Gate-2 NN shadow logging skipped: %s", exc)

    def record_ai_utterance(self, text: str = "", asked_question: bool | None = None) -> None:
        """Notifies Gate-2 dialogue tracker when A.Y.U. finishes speaking."""
        try:
            is_q = ("?" in (text or "")) if asked_question is None else bool(asked_question)
            self.nn_runtime.dialogue_tracker.record_ai_utterance(
                asked_question=is_q,
                text=text,
            )
        except Exception:
            pass

    # ── Voice Management (Multi-Voice ID) ─────────────────────────────────────

    def enroll_user_voice(
        self,
        samples: np.ndarray | bytes | Sequence[np.ndarray | bytes],
        sample_rate: int = 16000,
        voice_id: str = "primary",
        user_name: str | None = None,
    ) -> bool:
        """Enrolls a voice under a unique voice_id (supports single or multi-sample list)."""
        vid = user_name or voice_id
        return self.speaker_verifier.enroll_voice(
            samples=samples,
            sample_rate=sample_rate,
            voice_id=vid,
        )

    enroll_voice = enroll_user_voice

    def update_enrollment(
        self,
        samples: np.ndarray | bytes,
        sample_rate: int = 16000,
        voice_id: str = "primary",
        alpha: float = 0.08,
        bg_voice_detected: bool = False,
        force: bool = False,
    ) -> bool:
        """Incrementally adapts enrolled voiceprint when explicitly forced."""
        return self.speaker_verifier.update_enrollment(
            samples=samples,
            sample_rate=sample_rate,
            voice_id=voice_id,
            alpha=alpha,
            bg_voice_detected=bg_voice_detected,
            force=force,
        )

    def reset_enrollment(self) -> bool:
        """Wipes ALL enrolled voiceprints to restore open pass-through mode."""
        return self.speaker_verifier.reset_enrollment()

    def remove_voice(self, voice_id: str) -> bool:
        """Removes a specific enrolled voice by ID."""
        return self.speaker_verifier.remove_voice(voice_id)

    def list_voices(self) -> list[str]:
        """Returns all enrolled voice IDs."""
        return self.speaker_verifier.list_voices()

    # ── Input Monitoring ──────────────────────────────────────────────────────

    def start_input_monitor(self, poll_interval: float = 2.0) -> None:
        """Starts the keyboard/mouse activity background monitor."""
        from .input_monitor import InputActivityMonitor
        if self._input_monitor and self._input_monitor.is_running:
            return
        self._input_monitor = InputActivityMonitor(
            on_input_detected=self.record_physical_input,
            poll_interval=poll_interval,
        )
        self._input_monitor.start()

    def stop_input_monitor(self) -> None:
        """Stops the input activity monitor."""
        if self._input_monitor:
            self._input_monitor.stop()

    # ── Soft Cues & Telemetry Helpers ─────────────────────────────────────────

    def record_action_lease(self) -> None:
        """Opens or extends the Conversational Attention Lease (+10s)."""
        self.soft_cues.record_system_action()

    def record_physical_input(self) -> None:
        """Notifies pipeline of keyboard/mouse interaction telemetry."""
        self.soft_cues.record_physical_input()

    def record_interlocutor_detected(self) -> None:
        """Flags detection of an external human voice or rapid peer conversation."""
        self.soft_cues.record_interlocutor_detected()

    def _load_persisted_thresholds(self) -> None:
        if not self._thresholds_path.is_file():
            return
        try:
            data = json.loads(self._thresholds_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "high_threshold" in data and "low_threshold" in data:
                hi, lo = self._clamp_thresholds(data["high_threshold"], data["low_threshold"])
                self.arbiter.high_threshold = hi
                self.arbiter.low_threshold = lo
                logger.info("Loaded persisted arbiter thresholds: high=%.2f, low=%.2f", hi, lo)
        except Exception as e:
            logger.debug("Could not load persisted arbiter thresholds: %s", e)

    def _save_persisted_thresholds(self, high: float, low: float, labeled_count: int) -> None:
        hi, lo = self._clamp_thresholds(high, low)
        try:
            self._thresholds_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "high_threshold": round(hi, 3),
                "low_threshold": round(lo, 3),
                "labeled_count": int(labeled_count),
                "updated_at": time.time(),
            }
            self._thresholds_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as e:
            logger.warning("Could not save persisted arbiter thresholds: %s", e)

    @staticmethod
    def _clamp_thresholds(high: Any, low: Any) -> tuple[float, float]:
        hi = max(0.60, min(0.85, float(high)))
        lo = max(0.35, min(0.55, float(low)))
        if hi - lo < 0.15:
            lo = max(0.35, min(0.55, hi - 0.15))
            if hi - lo < 0.15:
                hi = min(0.85, lo + 0.15)
        return round(hi, 3), round(lo, 3)

    def _replay_labeled_events_to_dynamic_model(self) -> None:
        dyn = getattr(self.intent_classifier, "dynamic_model", None)
        sem = getattr(self.intent_classifier, "semantic_engine", None)
        if dyn is None and sem is None:
            return
        try:
            labeled = self.telemetry.get_all_labeled_events(allow_pseudo=False)
            for evt in labeled:
                lbl = evt.get("user_label")
                txt = (evt.get("transcript") or "").strip()
                if txt and lbl in ("to_ai", "to_human"):
                    w = float(evt.get("feedback_weight", 1.0))
                    if dyn is not None:
                        dyn.update_online(txt, lbl, weight=w)
            if sem is not None and labeled and not getattr(sem, "_mem_vecs", None):
                sem.train_from_events(labeled)
            if labeled:
                logger.info("Replayed %d explicit labeled events into DynamicAddresseeModel", len(labeled))
        except Exception as e:
            logger.debug("Could not replay labeled events: %s", e)

    def _detect_implicit_feedback(
        self,
        *,
        event_id: str,
        transcript: str,
        decision: ArbiterDecisionType,
        name_detected: bool,
        wake_word_detected: bool,
    ) -> None:
        clean = (transcript or "").strip()
        if not clean:
            return
        now = time.monotonic()

        # 1. Negative Interruption: within 4s of AI responding, user says abstention phrase
        prev_resp = getattr(self, "_last_responded_turn", None)
        if prev_resp is not None and (now - prev_resp["timestamp"]) <= 4.0:
            lower = clean.lower()
            if any(phrase in lower for phrase in _NEGATIVE_BARGE_PHRASES):
                self.record_feedback(
                    prev_resp["event_id"],
                    "to_human",
                    weight=1.0,
                    source="implicit_negative_barge_in",
                )
                self._last_responded_turn = None

        # 2. Self-Correction Retry: suppressed E1 followed within 12s by name/wake E2 with >= 0.40 Jaccard overlap
        prev_sup = getattr(self, "_last_suppressed_turn", None)
        if (
            decision == ArbiterDecisionType.RESPOND
            and (name_detected or wake_word_detected)
            and prev_sup is not None
            and (now - prev_sup["timestamp"]) <= 12.0
        ):
            ignore_toks = _STOPWORDS | set(_ASSISTANT_NAMES)
            t1 = {t for t in tokenize_words(prev_sup["transcript"]) if t not in ignore_toks}
            t2 = {t for t in tokenize_words(clean) if t not in ignore_toks}
            if t1 and t2:
                jaccard = len(t1 & t2) / len(t1 | t2)
                if jaccard >= 0.40:
                    self.record_feedback(
                        prev_sup["event_id"],
                        "to_ai",
                        weight=1.0,
                        source="implicit_self_correction",
                    )
                    self._last_suppressed_turn = None

        if decision in (ArbiterDecisionType.SILENCE, ArbiterDecisionType.OFFER_CONFIRMATION):
            self._last_suppressed_turn = {"event_id": event_id, "transcript": clean, "timestamp": now}
        elif decision == ArbiterDecisionType.RESPOND:
            self._last_responded_turn = {"event_id": event_id, "transcript": clean, "timestamp": now}

    def register_tool_domain_vocabulary(self, declarations: list[dict[str, Any]]) -> None:
        """Dynamically registers active tool names/descriptions with the intent classifier."""
        dyn = getattr(self.intent_classifier, "dynamic_model", None)
        if dyn is not None and hasattr(dyn, "register_tool_declarations"):
            dyn.register_tool_declarations(declarations)
        sem = getattr(self.intent_classifier, "semantic_engine", None)
        if sem is not None and hasattr(sem, "register_tool_declarations"):
            sem.register_tool_declarations(declarations)

    def _run_background_auto_calibrate(self) -> None:
        with self._cal_lock:
            if self._auto_calibrating:
                return
            self._auto_calibrating = True
        try:
            self.auto_calibrate()
        except Exception as e:
            logger.debug("Background auto-calibration failed: %s", e)
        finally:
            with self._cal_lock:
                self._auto_calibrating = False

    def record_feedback(
        self,
        event_id: str,
        label: str,
        weight: float = 1.0,
        source: str = "explicit",
    ) -> bool:
        """Labels a past event ('to_ai' or 'to_human'), updates online model, and triggers periodic calibration."""
        if label not in ("to_ai", "to_human"):
            return False
        ok = self.telemetry.record_feedback(event_id, label, weight=weight, source=source)
        if ok:
            dyn = getattr(self.intent_classifier, "dynamic_model", None)
            sem = getattr(self.intent_classifier, "semantic_engine", None)
            is_passive_ui_timeout = source == "ui_feedback" and float(weight) <= 0.5
            if (dyn is not None or sem is not None) and not is_passive_ui_timeout:
                for evt in self.telemetry.get_recent_events(limit=200):
                    if evt.get("event_id") == event_id:
                        txt = evt.get("transcript", "")
                        if dyn is not None:
                            dyn.update_online(txt, label, weight=float(weight) * 1.5)
                        if sem is not None:
                            sem.add_correction(txt, label, weight=float(weight))
                        break

            should_calibrate = False
            with self._cal_lock:
                self._feedback_since_calibration += 1
                if self._feedback_since_calibration >= 10 and not self._auto_calibrating:
                    self._feedback_since_calibration = 0
                    should_calibrate = True
            if should_calibrate:
                threading.Thread(
                    target=self._run_background_auto_calibrate,
                    name="AYU-AutoCalibrate",
                    daemon=True,
                ).start()
        return ok

    def get_metrics(self) -> dict[str, Any]:
        """Returns empirical False Accept Rate and False Reject Rate metrics."""
        return self.telemetry.compute_calibration_metrics()

    def get_chunk_weights(self, transcript: str) -> list[dict[str, Any]]:
        """
        Extracts unigram/bigram chunks from the transcript and returns their
        individual quantitative weight contribution to the addressee score.
        """
        if hasattr(self.intent_classifier, "get_chunk_weights"):
            return self.intent_classifier.get_chunk_weights(transcript)
        return []

    # ── Auto-Calibration & Training ───────────────────────────────────────────

    def auto_calibrate(self, far_weight: float = 2.0, frr_weight: float = 1.0) -> dict[str, Any]:
        """
        Runs full 3-tier auto-calibration:
        1. Mines vocabulary and auto-expands intent_classifier.map.
        2. Calibrates arbiter high/low thresholds via grid-search.
        3. Trains adaptive classifier feature weights via coordinate descent.
        """
        results: dict[str, Any] = {}

        # 1. Active Vocabulary Mining & Lexicon Expansion (retired in semantic_mode)
        if getattr(self.intent_classifier, "semantic_mode", False):
            results["vocabulary_mining"] = {
                "status": "skipped_semantic_mode",
                "new_words_added": 0,
            }
        else:
            vocab_result = self.telemetry.mine_vocabulary()
            results["vocabulary_mining"] = vocab_result
            if vocab_result.get("new_words_added", 0) > 0:
                if hasattr(self.intent_classifier, "reload_lexicon"):
                    self.intent_classifier.reload_lexicon()
                    logger.info("Hot-reloaded intent_classifier.map with %d new keywords", vocab_result["new_words_added"])

        # 2. Auto-calibrate arbiter thresholds
        threshold_result = self.telemetry.auto_calibrate_thresholds(
            far_weight=far_weight, frr_weight=frr_weight
        )
        results["threshold_calibration"] = threshold_result

        # Apply optimal thresholds if calibration succeeded
        if threshold_result.get("status") == "calibrated":
            hi, lo = self._clamp_thresholds(
                threshold_result["optimal_high_threshold"],
                threshold_result["optimal_low_threshold"],
            )
            self.arbiter.high_threshold = hi
            self.arbiter.low_threshold = lo
            self._save_persisted_thresholds(hi, lo, threshold_result.get("labeled_count", 0))
            logger.info(
                "Applied & persisted calibrated thresholds: high=%.2f, low=%.2f",
                self.arbiter.high_threshold, self.arbiter.low_threshold,
            )

        # 3. Train adaptive intent classifier if available
        if isinstance(self.intent_classifier, AdaptiveIntentClassifier):
            labeled_events = self.telemetry.get_all_labeled_events()
            training_result = self.intent_classifier.train_from_telemetry(labeled_events)
            results["intent_training"] = training_result
        else:
            results["intent_training"] = {"status": "skipped", "reason": "Using static heuristic classifier."}

        # 4. Per-registered-voice biometric threshold auto-calibration
        voice_thresholds = {
            vid: self.speaker_verifier.get_voice_threshold(vid)
            for vid in self.speaker_verifier.list_voices()
        }
        voice_cal = self.telemetry.auto_calibrate_voice_thresholds(
            voice_thresholds=voice_thresholds,
            far_weight=far_weight,
            frr_weight=frr_weight,
        )
        if voice_cal.get("updated_voices"):
            for vid, update_info in voice_cal["updated_voices"].items():
                self.speaker_verifier.update_voice_threshold(vid, update_info["new_threshold"])
        results["voice_threshold_calibration"] = voice_cal

        return results


# Re-export InputActivityMonitor for external consumers.
# The lazy import inside start_input_monitor() handles the case where
# pynput/ctypes aren't available at method-call time; this top-level
# import only populates the module namespace for `from filters import ...`.
try:
    from .input_monitor import InputActivityMonitor
except ImportError:
    InputActivityMonitor = None  # type: ignore


__all__ = [
    "SpeechAddresseePipeline",
    "SpeakerVerifier",
    "ContentIntentClassifier",
    "AdaptiveIntentClassifier",
    "IntentClassificationResult",
    "SemanticAddresseeEngine",
    "SemanticIntentScore",
    "SoftCuesEngine",
    "SoftCuesEvaluation",
    "ConfirmationArbiter",
    "ArbiterDecisionType",
    "ArbiterResult",
    "AddresseeTelemetry",
    "InputActivityMonitor",
]
