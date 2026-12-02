"""
src/speech/filters/telemetry.py
═══════════════════════════════════════════════════════════════════════════════
Session Telemetry, Dynamic Calibration & Auto-Threshold Engine for A.Y.U.

V2 Upgrade — Auto-Threshold Calibration:
- Computes optimal arbiter thresholds from labeled telemetry events.
- Grid-search over high/low threshold pairs minimizing weighted FAR+FRR.
- Triggers adaptive intent classifier training when enough labels exist.
- Append-only JSONL with 5 MB log rotation.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import (
    AMBIENT_SPEECH_LOG_FILE as _DEFAULT_AMBIENT_LOG_FILE,
    INTENT_CLASSIFIER_MAP_FALLBACK as _FALLBACK_MAP_PATH,
    INTENT_CLASSIFIER_MAP_PATH as _CANONICAL_MAP_PATH,
    SPEECH_TELEMETRY_DIR as _DEFAULT_TELEMETRY_DIR,
    SPEECH_TELEMETRY_LOG_FILE as _DEFAULT_LOG_FILE,
)

logger = logging.getLogger("AYU.Speech.Filters.Telemetry")

_MAX_LOG_BYTES = 5 * 1024 * 1024  # 5 MB log rotation threshold


class AddresseeTelemetry:
    """Manages real-world interaction logging, rotation, calibration, and auto-threshold tuning."""

    def __init__(
        self,
        log_path: Optional[Path] = None,
        max_bytes: int = _MAX_LOG_BYTES,
        ambient_log_path: Optional[Path] = None,
    ):
        self.log_path = Path(log_path) if log_path else _DEFAULT_LOG_FILE
        if ambient_log_path is not None:
            self.ambient_log_path = Path(ambient_log_path)
        elif log_path is None or self.log_path == _DEFAULT_LOG_FILE:
            self.ambient_log_path = _DEFAULT_AMBIENT_LOG_FILE
        else:
            self.ambient_log_path = self.log_path.parent / "ambient_speech.jsonl"
        self.max_bytes = max_bytes
        self._ensure_log_dir()

    def _ensure_log_dir(self) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.ambient_log_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.debug("[Telemetry] Could not create directory: %s", e)

    def _rotate_if_needed(self) -> None:
        """Rotates log file if it exceeds the maximum size limit."""
        try:
            if self.log_path.is_file() and self.log_path.stat().st_size > self.max_bytes:
                backup = self.log_path.with_name(f"{self.log_path.name}.1")
                if backup.is_file():
                    backup.unlink()
                self.log_path.rename(backup)
                logger.info("[Telemetry] Rotated telemetry log to %s", backup)
        except Exception as e:
            logger.debug("[Telemetry] Log rotation check failed: %s", e)

    def log_event(
        self,
        transcript: str,
        decision: str,
        confidence: float,
        speaker_similarity: float,
        intent_score: float,
        soft_adjustment: float,
        matched_voice_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Logs an addressee evaluation event for future calibration."""
        self._rotate_if_needed()
        event_id = f"EVT-{uuid.uuid4().hex[:8].upper()}"
        entry = {
            "type": "event",
            "event_id": event_id,
            "timestamp": time.time(),
            "transcript": transcript,
            "decision": decision,
            "confidence": round(confidence, 3),
            "speaker_similarity": round(speaker_similarity, 3),
            "intent_score": round(intent_score, 3),
            "soft_adjustment": round(soft_adjustment, 3),
            "matched_voice_id": matched_voice_id,
            "user_label": None,
            "is_error": False,
            "metadata": metadata or {},
        }
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.debug("[Telemetry] Failed to write event: %s", e)
        return event_id

    def log_ambient_speech(
        self,
        *,
        event_id: str,
        category: str,
        transcript: str,
        decision: str,
        speaker_verified: bool,
        matched_voice_id: Optional[str],
        best_candidate_voice_id: Optional[str],
        speaker_similarity: float,
        bg_voice_detected: bool,
        intent_type: str,
        reason: str,
        recent_turns: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """
        Persists rejected third-person voices and user speech directed to third parties
        into .logs/.ayu/logs/ambient_speech.jsonl with full timestamps for future cognitive wiring.
        """
        try:
            if self.ambient_log_path.is_file() and self.ambient_log_path.stat().st_size > self.max_bytes:
                backup = self.ambient_log_path.with_name(f"{self.ambient_log_path.name}.1")
                if backup.is_file():
                    backup.unlink()
                self.ambient_log_path.rename(backup)
        except Exception:
            pass

        now_ts = time.time()
        dt_iso = datetime.now().astimezone().isoformat()
        payload = {
            "ts": now_ts,
            "datetime": dt_iso,
            "event": "AMBIENT_OR_THIRD_PERSON_SPEECH",
            "data": {
                "event_id": event_id,
                "category": category,
                "transcript": (transcript or "").strip(),
                "decision": decision,
                "speaker_verified": bool(speaker_verified),
                "matched_voice_id": matched_voice_id,
                "best_candidate_voice_id": best_candidate_voice_id,
                "speaker_similarity": round(float(speaker_similarity), 3),
                "bg_voice_detected": bool(bg_voice_detected),
                "intent_type": intent_type,
                "reason": reason,
                "recent_turns": list(recent_turns or [])[-3:],
            },
        }
        try:
            self._ensure_log_dir()
            with open(self.ambient_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.debug("[Telemetry] Failed to write ambient speech log: %s", e)

    def record_feedback(
        self,
        event_id: str,
        user_label: str,  # "to_ai" | "to_human"
        weight: float = 1.0,
        source: str = "explicit",
    ) -> bool:
        """
        Appends an immutable feedback record without rewriting the entire JSONL file.
        O(1) append preserves disk I/O performance at scale.
        """
        feedback_entry = {
            "type": "feedback",
            "event_id": event_id,
            "user_label": user_label,
            "weight": float(weight),
            "source": str(source),
            "timestamp": time.time(),
        }
        try:
            self._ensure_log_dir()
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(feedback_entry) + "\n")
            return True
        except Exception as e:
            logger.warning("[Telemetry] Could not record feedback: %s", e)
            return False

    def get_recent_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Retrieves the most recent recorded evaluation events with feedback applied."""
        if not self.log_path.is_file():
            return []

        events_map: Dict[str, Dict[str, Any]] = {}
        events_order: List[str] = []

        try:
            with open(self.log_path, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                    except Exception:
                        continue

                    rec_type = record.get("type", "event")
                    evt_id = record.get("event_id")

                    if rec_type == "event" and evt_id:
                        events_map[evt_id] = record
                        events_order.append(evt_id)
                    elif rec_type == "feedback" and evt_id and evt_id in events_map:
                        lbl = record.get("user_label")
                        evt = events_map[evt_id]
                        evt["user_label"] = lbl
                        evt["feedback_weight"] = float(record.get("weight", 1.0))
                        evt["feedback_source"] = str(record.get("source", "explicit"))
                        dec = evt.get("decision")
                        if lbl == "to_human" and dec == "RESPOND":
                            evt["is_error"] = True
                            evt["error_type"] = "FALSE_ACCEPT"
                        elif lbl == "to_ai" and dec == "SILENCE":
                            evt["is_error"] = True
                            evt["error_type"] = "FALSE_REJECT"

            ordered = [events_map[eid] for eid in events_order if eid in events_map]
            return ordered[-limit:]
        except Exception as e:
            logger.debug("[Telemetry] Failed to read events: %s", e)
            return []

    def get_all_labeled_events(
        self,
        allow_pseudo: bool = False,
        include_passive_ui_timeouts: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Returns all events with explicit user labels applied.
        Passive low-weight UI confirmation timeouts (source='ui_feedback', weight<=0.5)
        are excluded from calibration/training by default so ignored confirmation popups
        do not poison intent weights or thresholds.
        """
        all_events = self.get_recent_events(limit=100000)
        explicit = [
            e for e in all_events
            if e.get("user_label") in ("to_ai", "to_human")
            and (
                include_passive_ui_timeouts
                or not (
                    e.get("feedback_source") == "ui_feedback"
                    and float(e.get("feedback_weight", 1.0)) <= 0.5
                )
            )
        ]
        if len(explicit) >= 10 or not allow_pseudo:
            return explicit

        # Optional self-supervised fallback only when explicitly requested
        labeled = list(explicit)
        seen_ids = {e.get("event_id") for e in explicit}

        for evt in all_events:
            eid = evt.get("event_id")
            if eid in seen_ids:
                continue
            txt = (evt.get("transcript") or "").strip()
            if not txt:
                continue
            dec = evt.get("decision")
            conf = float(evt.get("confidence", 0.0) or 0.0)
            reason = (evt.get("metadata") or {}).get("reason", "")

            if dec == "RESPOND" and conf >= 0.75:
                cp = dict(evt)
                cp["user_label"] = "to_ai"
                labeled.append(cp)
            elif dec == "SILENCE" and conf <= 0.40 and reason not in ("SPEAKER_MISMATCH", "VAD_REJECTED"):
                cp = dict(evt)
                cp["user_label"] = "to_human"
                labeled.append(cp)

        return labeled

    def compute_calibration_metrics(self, allow_pseudo: bool = False) -> Dict[str, Any]:
        """
        Computes empirical False Accept Rate and False Reject Rate
        from all labeled events.
        """
        events = self.get_recent_events(limit=1000)
        explicit = [e for e in events if e.get("user_label") in ("to_ai", "to_human")]
        labeled = explicit if (len(explicit) >= 10 or not allow_pseudo) else self.get_all_labeled_events(allow_pseudo=True)

        total_labeled = len(labeled)
        if total_labeled == 0:
            return {
                "total_events": len(events),
                "total_labeled": 0,
                "status": "Awaiting labeled session data. Mark events on Dashboard to calibrate.",
                "false_accept_rate": 0.0,
                "false_reject_rate": 0.0,
            }

        true_human = [e for e in labeled if e["user_label"] == "to_human"]
        true_ai = [e for e in labeled if e["user_label"] == "to_ai"]

        false_accepts = sum(1 for e in true_human if e.get("decision") == "RESPOND")
        false_rejects = sum(1 for e in true_ai if e.get("decision") == "SILENCE")

        far = (false_accepts / len(true_human)) if true_human else 0.0
        frr = (false_rejects / len(true_ai)) if true_ai else 0.0

        advice = "Thresholds are well balanced."
        if far > 0.10:
            advice = "High interruption rate. Recommend raising high_threshold (e.g. from 0.75 to 0.80)."
        elif frr > 0.15:
            advice = "High ignore rate. Recommend lowering high_threshold (e.g. from 0.75 to 0.70)."

        return {
            "total_events": len(events),
            "total_labeled": total_labeled,
            "true_human_samples": len(true_human),
            "true_ai_samples": len(true_ai),
            "false_accept_count": false_accepts,
            "false_reject_count": false_rejects,
            "false_accept_rate": round(far, 3),
            "false_reject_rate": round(frr, 3),
            "calibration_advice": advice,
        }

    # ── Auto-Threshold Calibration ────────────────────────────────────────────

    def auto_calibrate_thresholds(
        self,
        far_weight: float = 2.0,
        frr_weight: float = 1.0,
    ) -> Dict[str, Any]:
        """
        Grid-searches for optimal high_threshold and low_threshold values
        that minimize weighted FAR + FRR on the labeled telemetry data.

        Args:
            far_weight: Penalty multiplier for false accepts (AI interrupting).
                        Default 2.0 (interrupting is worse than ignoring).
            frr_weight: Penalty multiplier for false rejects (AI ignoring).

        Returns:
            Dict with optimal thresholds, expected FAR/FRR, and status.
        """
        labeled = self.get_all_labeled_events()

        if len(labeled) < 20:
            return {
                "status": "insufficient_data",
                "labeled_count": len(labeled),
                "minimum_required": 20,
                "advice": "Need at least 20 labeled events. Use record_feedback() to label more sessions.",
            }

        # Extract confidence scores and ground-truth labels
        scored_events = []
        for evt in labeled:
            conf = evt.get("confidence")
            label = evt.get("user_label")
            if conf is not None and label:
                scored_events.append({
                    "confidence": float(conf),
                    "intent_score": float(evt.get("intent_score", 0.0)),
                    "is_to_ai": label == "to_ai",
                })

        if len(scored_events) < 20:
            return {"status": "insufficient_scored_data", "count": len(scored_events)}

        best_loss = float("inf")
        best_high = 0.75
        best_low = 0.45

        # Grid search over threshold pairs
        for high_t_int in range(60, 96, 2):  # 0.60 to 0.94
            high_t = high_t_int / 100.0
            for low_t_int in range(25, high_t_int - 4, 2):  # 0.25 to high-0.06
                low_t = low_t_int / 100.0

                false_accepts = 0
                false_rejects = 0
                total_human = 0
                total_ai = 0

                for evt in scored_events:
                    conf = evt["confidence"]
                    is_ai = evt["is_to_ai"]

                    if is_ai:
                        total_ai += 1
                        if conf < low_t:  # Would be SILENCE
                            false_rejects += 1
                    else:
                        total_human += 1
                        if conf >= high_t:  # Would be RESPOND
                            false_accepts += 1

                far = (false_accepts / total_human) if total_human > 0 else 0.0
                frr = (false_rejects / total_ai) if total_ai > 0 else 0.0

                loss = (far * far_weight) + (frr * frr_weight)

                if loss < best_loss:
                    best_loss = loss
                    best_high = high_t
                    best_low = low_t

        # Compute FAR/FRR at optimal thresholds for reporting
        fa_at_best = 0
        fr_at_best = 0
        t_human = sum(1 for e in scored_events if not e["is_to_ai"])
        t_ai = sum(1 for e in scored_events if e["is_to_ai"])

        for evt in scored_events:
            if not evt["is_to_ai"] and evt["confidence"] >= best_high:
                fa_at_best += 1
            if evt["is_to_ai"] and evt["confidence"] < best_low:
                fr_at_best += 1

        return {
            "status": "calibrated",
            "labeled_count": len(scored_events),
            "optimal_high_threshold": round(best_high, 2),
            "optimal_low_threshold": round(best_low, 2),
            "expected_far": round(fa_at_best / t_human, 3) if t_human > 0 else 0.0,
            "expected_frr": round(fr_at_best / t_ai, 3) if t_ai > 0 else 0.0,
            "far_weight": far_weight,
            "frr_weight": frr_weight,
            "advice": f"Set arbiter thresholds to high={best_high:.2f}, low={best_low:.2f} for optimal balance.",
        }

    # ── Active Vocabulary Mining (Lexicon Expansion) ──────────────────────────

    def mine_vocabulary(
        self,
        min_occurrences: int = 3,
        min_confidence: float = 0.75,
        map_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """
        Mines frequent unigrams and bigrams from labeled telemetry turns ('to_ai' vs 'to_human'),
        evaluates statistical bias, and auto-appends qualified keywords to intent_classifier.map.
        """
        target_map = Path(map_path) if map_path else _CANONICAL_MAP_PATH
        if not target_map.is_file() and _FALLBACK_MAP_PATH.is_file():
            target_map = _FALLBACK_MAP_PATH
        labeled = self.get_all_labeled_events()
        if len(labeled) < 10:
            return {
                "status": "insufficient_data",
                "labeled_count": len(labeled),
                "minimum_required": 10,
                "new_words_added": 0,
            }

        _STOPWORDS = {
            "the", "is", "a", "an", "and", "or", "in", "on", "at", "to", "for", "of",
            "with", "by", "from", "up", "about", "into", "over", "after", "it", "this",
            "that", "these", "those", "my", "your", "his", "her", "their", "our", "me",
            "you", "him", "us", "them", "i", "we", "he", "she", "they", "be", "am",
            "are", "was", "were", "been", "being", "have", "has", "had", "do", "does",
            "did", "will", "would", "could", "should", "what", "when", "where", "which",
            "who", "why", "how", "can", "hai", "hain", "tha", "thi", "ko", "se", "mein",
            "par", "ke", "ki", "ka", "aur", "ya", "toh", "ye", "wo", "woh", "ab", "kab",
            "jab", "bhi", "kya", "kyun", "not", "no", "yes", "haan", "nahi", "na",
            "que", "raha", "rahi", "rahe",
        }

        ai_counts: Dict[str, int] = {}
        human_counts: Dict[str, int] = {}

        for evt in labeled:
            txt = (evt.get("transcript") or "").strip().lower()
            label = evt.get("user_label")
            words = [w for w in re.findall(r"\b[a-zA-Z0-9_\-\.]+\b", txt) if len(w) >= 4 and w not in _STOPWORDS]

            # Unigrams
            for w in words:
                if label == "to_ai":
                    ai_counts[w] = ai_counts.get(w, 0) + 1
                elif label == "to_human":
                    human_counts[w] = human_counts.get(w, 0) + 1

            # Bigrams
            raw_words = re.findall(r"\b[a-zA-Z0-9_\-\.]+\b", txt)
            for i in range(len(raw_words) - 1):
                bg = f"{raw_words[i]} {raw_words[i+1]}"
                if raw_words[i] not in _STOPWORDS or raw_words[i+1] not in _STOPWORDS:
                    if label == "to_ai":
                        ai_counts[bg] = ai_counts.get(bg, 0) + 1
                    elif label == "to_human":
                        human_counts[bg] = human_counts.get(bg, 0) + 1

        # Load existing map
        lexicon_map: Dict[str, Any] = {}
        if target_map.is_file():
            try:
                with open(target_map, "r", encoding="utf-8") as f:
                    lexicon_map = json.load(f)
            except Exception as e:
                logger.warning("Could not load %s for mining: %s", target_map, e)

        learned_dict = lexicon_map.setdefault("learned_keywords", {})
        existing_imperatives = set(lexicon_map.setdefault("assistant_imperatives", []))
        existing_interrogatives = set(lexicon_map.setdefault("assistant_interrogatives", []))
        existing_vocatives = set(lexicon_map.setdefault("peer_social_vocatives", []))
        existing_idioms = set(lexicon_map.setdefault("peer_social_idioms", []))

        all_candidates = set(ai_counts.keys()).union(set(human_counts.keys()))
        new_additions: List[Dict[str, Any]] = []

        for candidate in all_candidates:
            n_ai = ai_counts.get(candidate, 0)
            n_human = human_counts.get(candidate, 0)
            total = n_ai + n_human

            if total < min_occurrences:
                continue

            conf_ai = n_ai / total
            conf_human = n_human / total
            is_bigram = " " in candidate

            if conf_ai >= min_confidence and n_ai >= min_occurrences:
                cat = "assistant_interrogatives" if is_bigram else "assistant_imperatives"
                if candidate not in existing_imperatives and candidate not in existing_interrogatives:
                    learned_dict[candidate] = {
                        "category": cat,
                        "confidence": round(conf_ai, 3),
                        "occurrences": total,
                        "ratio": round((n_ai + 0.1) / (n_human + 0.1), 2),
                    }
                    if is_bigram:
                        existing_interrogatives.add(candidate)
                        lexicon_map["assistant_interrogatives"].append(candidate)
                    else:
                        existing_imperatives.add(candidate)
                        lexicon_map["assistant_imperatives"].append(candidate)
                    new_additions.append({"keyword": candidate, "category": cat, "confidence": round(conf_ai, 3)})

            elif conf_human >= min_confidence and n_human >= min_occurrences:
                cat = "peer_social_idioms" if is_bigram else "peer_social_vocatives"
                if candidate not in existing_vocatives and candidate not in existing_idioms:
                    learned_dict[candidate] = {
                        "category": cat,
                        "confidence": round(conf_human, 3),
                        "occurrences": total,
                        "ratio": round((n_human + 0.1) / (n_ai + 0.1), 2),
                    }
                    if is_bigram:
                        existing_idioms.add(candidate)
                        lexicon_map["peer_social_idioms"].append(candidate)
                    else:
                        existing_vocatives.add(candidate)
                        lexicon_map["peer_social_vocatives"].append(candidate)
                    new_additions.append({"keyword": candidate, "category": cat, "confidence": round(conf_human, 3)})

        # Save back to map if new additions were found
        if new_additions and target_map:
            try:
                target_map.parent.mkdir(parents=True, exist_ok=True)
                with open(target_map, "w", encoding="utf-8") as f:
                    json.dump(lexicon_map, f, indent=2)
                logger.info("Auto-expanded %s with %d new keywords", target_map, len(new_additions))
            except Exception as e:
                logger.warning("Could not save updated map: %s", e)

        return {
            "status": "mined",
            "labeled_count": len(labeled),
            "new_words_added": len(new_additions),
            "new_additions": new_additions,
            "total_learned": len(learned_dict),
        }

    # ── Per-Registered-Voice Biometric Threshold Calibration ──────────────────

    def auto_calibrate_voice_thresholds(
        self,
        voice_thresholds: Dict[str, float],
        far_weight: float = 2.0,
        frr_weight: float = 1.0,
    ) -> Dict[str, Any]:
        """
        Calibrates biometric similarity thresholds independently per enrolled voice_id
        using labeled telemetry events (to_ai vs to_human / SPEAKER_MISMATCH retries).
        """
        if not voice_thresholds:
            return {"status": "skipped", "reason": "No enrolled voices."}

        labeled = self.get_all_labeled_events()
        if not labeled:
            return {"status": "insufficient_data", "updated_voices": {}}

        per_voice_samples: Dict[str, List[Tuple[float, bool]]] = {vid: [] for vid in voice_thresholds}
        for evt in labeled:
            meta = evt.get("metadata") or {}
            vid = (
                evt.get("matched_voice_id")
                or meta.get("matched_voice_id")
                or meta.get("best_candidate_voice_id")
            )
            if not vid or vid not in per_voice_samples:
                continue
            sim = evt.get("speaker_similarity")
            if sim is None:
                continue
            is_owner_ai = evt.get("user_label") == "to_ai"
            per_voice_samples[vid].append((float(sim), is_owner_ai))

        updated_voices: Dict[str, Dict[str, Any]] = {}
        for vid, samples in per_voice_samples.items():
            if len(samples) < 8:
                continue
            pos = [s for s, is_pos in samples if is_pos]
            neg = [s for s, is_pos in samples if not is_pos]
            if not pos:
                continue

            current_th = float(voice_thresholds[vid])
            best_th = current_th
            best_loss = float("inf")

            for th_int in range(28, 73, 2):
                th = th_int / 100.0
                frr = sum(1 for s in pos if s < th) / len(pos)
                far = (sum(1 for s in neg if s >= th) / len(neg)) if neg else 0.0
                # Mild regularization toward current threshold to avoid sudden jumps
                reg = abs(th - current_th) * 0.05
                loss = (far * far_weight) + (frr * frr_weight) + reg
                if loss < best_loss:
                    best_loss = loss
                    best_th = th

            if abs(best_th - current_th) >= 0.015:
                updated_voices[vid] = {
                    "old_threshold": round(current_th, 3),
                    "new_threshold": round(best_th, 3),
                    "samples": len(samples),
                }

        return {
            "status": "calibrated" if updated_voices else "unchanged",
            "updated_voices": updated_voices,
        }


__all__ = ["AddresseeTelemetry"]
