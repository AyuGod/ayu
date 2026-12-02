"""
src/speech/filters/intent_classifier.py
═══════════════════════════════════════════════════════════════════════════════
Content-Based Intent & Addressee Classifier with Dynamic Lexicon & Learning

Features:
- Dynamic Lexicon Expansion: Loads keyword routing matrices from
  `.config/models/intent_classifier.map` with automatic seed fallback.
- Chunk Weight Analysis: `get_chunk_weights(text)` extracts unigram/bigram
  chunks and their quantitative contribution to the decision.
- Self-Tuning Weights: `AdaptiveIntentClassifier` learns optimal weights
  from telemetry feedback via coordinate descent.
- Hot-Reloading: `reload_lexicon()` applies new learned words in real time.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .dynamic_model import (
    DynamicAddresseeModel,
    contains_phrase_tokens,
    tokenize_words,
)
from .semantic_intent import SemanticAddresseeEngine

from core.config import (
    INTENT_CLASSIFIER_MAP_FALLBACK as _FALLBACK_MAP_PATH,
    INTENT_CLASSIFIER_MAP_PATH as _CANONICAL_MAP_PATH,
    INTENT_LEARNED_WEIGHTS_FILE as _WEIGHTS_FILE,
)

logger = logging.getLogger("AYU.Speech.Filters.IntentClassifier")


# ── Built-in Seed Defaults (Fallback when .map is absent) ─────────────────────

_SEED_IMPERATIVES: Set[str] = {
    "find", "locate", "search", "check", "open", "launch", "run", "start",
    "stop", "kill", "close", "show", "tell", "read", "write", "edit",
    "modify", "create", "delete", "remove", "update", "switch", "enable",
    "disable", "turn", "set", "clear", "reset", "calculate", "summarize",
    "explain", "help", "dhundo", "dhoondho", "dekho", "kholo", "chalao",
    "band", "batao", "bata",
    "try", "test", "look", "use", "retry", "redo", "apply", "type",
    "put", "add", "filter", "sort", "koshish", "badlo",
    "hey", "hello", "hi", "listen", "wait", "speak", "talk", "hear",
    "देखो", "बताओ", "खोलो", "चलाओ", "ढूँढो", "ढूंढो", "बंद", "समझाओ", "चेक",
}

_SEED_INTERROGATIVES: List[str] = [
    "can you", "could you", "would you", "will you", "where is", "where are",
    "what is", "what are", "who is", "who was", "how do", "how to", "why did",
    "is there", "are there", "what happened", "kahan hai", "kya hai", "kaise",
    "kidhar hai", "kaun hai",
    "why are you", "why are", "why aren't", "why is", "why don't", "why",
    "are you", "do you", "did you", "can you hear", "what is happening",
    "what the", "what's happening", "how are you",
    "how you have been", "how have you been", "how have you", "how are you doing",
    "how's it going", "how is it going", "what can you do", "what can you",
    "what do you know", "what do you think", "what do you", "what are you",
    "tell me about", "tell me", "show me", "can you see", "do you see",
    "do you know", "who are you", "what should i", "what should we",
    "kya kar sakte ho", "kaisa chal raha hai", "kya chal raha hai", "kya haal hai",
    "kaise ho", "kaisa", "kuch batao", "batao", "samjhao",
    "क्या तुम्हें", "क्या आपको", "क्या आप", "क्या तुम", "दिख रहा है", "दिख रहा",
    "दिख रही", "दिखता है", "स्क्रीन", "कुछ बताओ", "अपने बारे में", "कहाँ है",
    "किधर है", "कौन है", "कौन सी", "कर सकते हो", "कर सकती हो", "क्या",
]

_SEED_PEER_VOCATIVES: List[str] = [
    "bhai", "bro", "yaar", "mummy", "mom", "papa", "dad", "dude", "buddy",
    "bhabhi", "dost", "sun", "arre", "arey", "oye",
    "भाई", "यार", "मम्मी", "पापा", "भाभी", "दोस्त", "अरे", "ओये", "चाचू", "अबे", "बेटा",
]

_SEED_PEER_IDIOMS: List[str] = [
    "tune dekha", "tune kiya", "tune bola", "did you see", "did you go",
    "did you eat", "did you hear", "call pe hu", "on a call", "kal milte",
    "chai peene", "khana khaya", "pizza", "water", "paani", "movie dekha",
    "tu bata", "tum batao",
    "खाना खाया", "चाय पीने", "फ़ोन कर", "फोन कर", "बात कर", "कल मिलते",
    "पानी ले आ", "पानी ले आना", "पत्ते खेल",
]

_THIRD_PERSON_NARRATIVE_CUES: Tuple[str, ...] = (
    "उसने", "उसको", "उन्होंने", "वो बोला", "वो बोली", "किसको बोल",
    "मेरे भाई को", "bhai ko", "papa ko", "mummy ko", "dost ko",
    "phone kar dena", "call him", "call her", "tell him", "tell her",
    "he said", "she said", "they said",
)


def _load_or_create_map(map_path: Optional[Path] = None) -> Dict[str, Any]:
    """Loads intent_classifier.map or initializes with seed defaults."""
    if map_path is not None:
        target = Path(map_path)
    elif _CANONICAL_MAP_PATH.is_file():
        target = _CANONICAL_MAP_PATH
    elif _FALLBACK_MAP_PATH.is_file():
        target = _FALLBACK_MAP_PATH
    else:
        target = _CANONICAL_MAP_PATH

    if target.is_file():
        try:
            with open(target, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception as e:
            logger.warning("Could not read %s (%s), initializing from seed defaults", target, e)

    seed_data = {
        "version": "1.0",
        "assistant_imperatives": sorted(list(_SEED_IMPERATIVES)),
        "assistant_interrogatives": list(_SEED_INTERROGATIVES),
        "peer_social_vocatives": list(_SEED_PEER_VOCATIVES),
        "peer_social_idioms": list(_SEED_PEER_IDIOMS),
        "learned_keywords": {},
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(seed_data, f, indent=2)
        logger.info("Initialized %s with seed defaults", target)
    except Exception as e:
        logger.debug("Could not write seed map to %s: %s", target, e)

    return seed_data


@dataclass
class IntentClassificationResult:
    score: float  # 0.0 (Pure peer chatter) to 1.0 (Definite AI command)
    intent_type: str  # "ASSISTANT_COMMAND" | "ASSISTANT_QUERY" | "FOLLOWUP" | "PEER_CHATTER"
    actionability: float
    peer_penalty: float
    is_device_directed: bool
    explanation: str
    third_person_directed: bool = False


# ── Feature Extraction ────────────────────────────────────────────────────────

def _extract_features(
    text_lower: str,
    words: List[str],
    has_active_task_lease: bool,
    imperatives: Optional[Set[str]] = None,
    interrogatives: Optional[Tuple[str, ...]] = None,
    peer_vocatives: Optional[Tuple[str, ...]] = None,
    peer_idioms: Optional[Tuple[str, ...]] = None,
    learned_keywords: Optional[Dict[str, Any]] = None,
) -> Dict[str, float]:
    """
    Extracts raw signal features from transcript text using the active lexicon matrices.
    """
    imp_set = imperatives if imperatives is not None else _SEED_IMPERATIVES
    interr_tuple = interrogatives if interrogatives is not None else tuple(_SEED_INTERROGATIVES)
    voc_tuple = peer_vocatives if peer_vocatives is not None else tuple(_SEED_PEER_VOCATIVES)
    idiom_tuple = peer_idioms if peer_idioms is not None else tuple(_SEED_PEER_IDIOMS)
    learned = learned_keywords or {}

    features: Dict[str, float] = {}
    word_count = len(words)
    word_set = set(words)

    # 1. Imperative verb position (exact token lookup)
    first_word = words[0] if words else ""
    if first_word in imp_set:
        features["imperative_first"] = 1.0
    elif any(w in imp_set for w in words[:3]):
        features["imperative_near"] = 1.0

    # 2. Interrogative pattern (exact phrase token boundary match — never subword)
    for interr in interr_tuple:
        if contains_phrase_tokens(words, interr):
            features["interrogative"] = 1.0
            interr_tokens = set(tokenize_words(interr))
            if interr_tokens & {
                "you", "tum", "aap", "tera", "apne", "tell", "show",
                "can", "what", "do", "how", "kaisa", "kya", "sakte",
                "batao", "chal", "तुम्हें", "आपको", "तुम", "आप", "अपने",
                "दिख", "दिखाओ", "बताओ", "सकते",
            }:
                features["direct_assistant_query"] = 1.0
            break

    # 3. Code/system reference
    has_system_target = bool(
        re.search(r"(\.[a-zA-Z0-9]{1,5}\b|[A-Za-z]:[\\\/]|drive|folder|directory|file|code|repo|terminal|test|system|status|commit|git|branch|cpu|ram|memory|battery|network|api|server|device|devices|logs|request|unauthorized|स्क्रीन|स्क्रीनशॉट|कैमरा|फाइल|कोड|सिस्टम|सर्च|रेलवे|पोस्ट|सवाल|प्रश्न)", text_lower)
    )
    if has_system_target:
        features["system_target"] = 1.0

    # 4. Follow-up fragment
    if has_active_task_lease and word_count <= 8:
        followup_cues = (
            "what happened", "open it", "check again", "why", "second one", "show me",
            "where is it", "try again", "find again", "look again", "do it",
        )
        has_lead = bool(
            features.get("imperative_first")
            or features.get("imperative_near")
            or features.get("interrogative")
            or (words and words[0] in imp_set)
            or (words and words[0] in ("what", "where", "how", "why", "open", "show", "it", "try", "check", "find", "use", "test", "that", "this", "yes", "no", "again", "sure"))
        )
        if any(contains_phrase_tokens(words, fc) for fc in followup_cues) or has_lead:
            features["followup"] = 1.0

    # 5. Peer vocative vs Colloquial address prefix (exact whole-word boundary only!)
    for voc in voc_tuple:
        if contains_phrase_tokens(words, voc):
            has_actionable_lead = bool(
                features.get("imperative_first")
                or features.get("imperative_near")
                or features.get("interrogative")
                or features.get("system_target")
            )
            voc_tokens = tokenize_words(voc)
            is_prefix = bool(voc_tokens and len(words) >= len(voc_tokens) and list(words[: len(voc_tokens)]) == voc_tokens)
            if is_prefix and has_actionable_lead:
                features["colloquial_vocative_prefix"] = 1.0
            else:
                features["peer_vocative"] = 1.0
            break

    # 6. Peer idiom (exact phrase token boundary match — never subword)
    for idiom in idiom_tuple:
        if contains_phrase_tokens(words, idiom):
            features["peer_idiom"] = 1.0
            break

    # 6b. Third-person narrative / talking-about-someone cue (unless system target present)
    if not features.get("system_target"):
        for tp_cue in _THIRD_PERSON_NARRATIVE_CUES:
            if contains_phrase_tokens(words, tp_cue):
                features["third_person_narrative"] = 1.0
                break

    # 7. Learned keywords contribution (exact token/phrase match — NEVER raw substring!)
    for kw, meta in learned.items():
        if contains_phrase_tokens(words, kw):
            cat = meta.get("category", "")
            conf = float(meta.get("confidence", 0.8))
            if cat in ("assistant_imperatives", "assistant_interrogatives", "system_targets"):
                features["learned_ai_boost"] = max(features.get("learned_ai_boost", 0.0), conf)
            elif cat in ("peer_social_vocatives", "peer_social_idioms"):
                if not features.get("colloquial_vocative_prefix"):
                    features["learned_peer_penalty"] = max(features.get("learned_peer_penalty", 0.0), conf)

    features["word_count"] = float(word_count)
    return features


def _compute_intent_components(
    features: Dict[str, float],
    weights: Dict[str, float],
) -> Tuple[float, float, float]:
    """
    Computes (raw_score, actionability, peer_penalty) from extracted features and weights.
    """
    actionability = 0.0
    peer_penalty = 0.0

    if features.get("imperative_first"):
        actionability += weights["imperative_first"]
    elif features.get("imperative_near"):
        actionability += weights["imperative_near"]

    if features.get("interrogative"):
        actionability += weights["interrogative"]
        if features.get("direct_assistant_query"):
            actionability += 0.20  # Boost queries directly addressing the assistant

    if features.get("system_target"):
        actionability += weights["system_target"]

    if features.get("learned_ai_boost"):
        actionability += features["learned_ai_boost"] * 0.35

    if features.get("followup"):
        actionability += weights["followup"]

    # Peer penalties
    if features.get("colloquial_vocative_prefix"):
        peer_penalty += 0.05
    elif features.get("peer_vocative"):
        peer_penalty += weights["peer_vocative_penalty"]

    if features.get("peer_idiom"):
        peer_penalty += weights["peer_idiom_penalty"]
    if features.get("third_person_narrative"):
        peer_penalty += 0.35
    if features.get("learned_peer_penalty"):
        peer_penalty += features["learned_peer_penalty"] * 0.40

    # Peer collision shield
    if (features.get("peer_idiom") or features.get("peer_vocative") or features.get("third_person_narrative")) and not features.get("colloquial_vocative_prefix"):
        if peer_penalty > 0:
            actionability = actionability * weights["peer_collision_damping"]

    capped_actionability = min(weights["actionability_cap"], actionability)
    raw_score = weights["baseline_score"] + capped_actionability - peer_penalty
    final_score = max(0.0, min(1.0, raw_score))
    return final_score, actionability, peer_penalty


def _compute_raw_score(features: Dict[str, float], weights: Dict[str, float]) -> float:
    """
    Shared scoring formula used by both inference (classify_intent) and
    training (AdaptiveIntentClassifier._compute_loss).
    """
    final_score, _, _ = _compute_intent_components(features, weights)
    return final_score


class ContentIntentClassifier:
    """Classifies whether spoken transcripts are directed at A.Y.U or third parties."""

    DEFAULT_WEIGHTS = {
        "imperative_first": 0.45,
        "imperative_near": 0.30,
        "interrogative": 0.35,
        "system_target": 0.25,
        "followup": 0.40,
        "peer_vocative_penalty": 0.50,
        "peer_idiom_penalty": 0.45,
        "peer_collision_damping": 0.40,
        "actionability_cap": 0.65,
        "baseline_score": 0.25,
    }

    def __init__(
        self,
        high_confidence_threshold: float = 0.75,
        weights: Optional[Dict[str, float]] = None,
        map_path: Optional[Path] = None,
        semantic_mode: bool = True,
        semantic_head_path: Optional[Path] = None,
        semantic_memory_path: Optional[Path] = None,
    ):
        self.high_threshold = high_confidence_threshold
        self.weights = dict(self.DEFAULT_WEIGHTS)
        if weights:
            self.weights.update(weights)

        self.map_path = Path(map_path) if map_path else _CANONICAL_MAP_PATH
        self.semantic_mode = bool(semantic_mode)
        self.dynamic_model = DynamicAddresseeModel()
        self.semantic_engine: Optional[SemanticAddresseeEngine] = (
            SemanticAddresseeEngine(
                head_path=semantic_head_path,
                memory_path=semantic_memory_path,
            )
            if self.semantic_mode
            else None
        )
        self.reload_lexicon()

    def reload_lexicon(self) -> None:
        """Loads or reloads the active lexicon from intent_classifier.map."""
        self.lexicon_map = _load_or_create_map(self.map_path)
        self.assistant_imperatives: Set[str] = set(self.lexicon_map.get("assistant_imperatives", []))
        self.assistant_interrogatives: Tuple[str, ...] = tuple(self.lexicon_map.get("assistant_interrogatives", []))
        self.peer_social_vocatives: Tuple[str, ...] = tuple(self.lexicon_map.get("peer_social_vocatives", []))
        self.peer_social_idioms: Tuple[str, ...] = tuple(self.lexicon_map.get("peer_social_idioms", []))
        self.learned_keywords: Dict[str, Any] = dict(self.lexicon_map.get("learned_keywords", {}))
        logger.debug(
            "Loaded lexicon map: %d imperatives, %d interrogatives, %d vocatives, %d idioms, %d learned",
            len(self.assistant_imperatives), len(self.assistant_interrogatives),
            len(self.peer_social_vocatives), len(self.peer_social_idioms),
            len(self.learned_keywords),
        )

    def get_chunk_weights(self, transcript: str) -> List[Dict[str, Any]]:
        """
        Decomposes transcript into unigram/bigram chunks and returns the exact
        weight contribution of each detected chunk.
        """
        clean_text = (transcript or "").strip().lower()
        if not clean_text:
            return []

        words = re.findall(r"\b[a-zA-Z0-9_\-\.]+\b", clean_text)
        chunks: List[Dict[str, Any]] = []

        # Check unigrams
        for idx, word in enumerate(words):
            if word in self.assistant_imperatives:
                w = self.weights["imperative_first"] if idx == 0 else self.weights["imperative_near"]
                chunks.append({"chunk": word, "category": "assistant_imperatives", "weight": round(w, 3)})
            elif word in self.peer_social_vocatives:
                chunks.append({"chunk": word, "category": "peer_social_vocatives", "weight": -round(self.weights["peer_vocative_penalty"], 3)})
            elif word in self.learned_keywords:
                meta = self.learned_keywords[word]
                cat = meta.get("category", "")
                conf = float(meta.get("confidence", 0.8))
                sign = +1 if "assistant" in cat or "target" in cat else -1
                chunks.append({"chunk": word, "category": f"learned:{cat}", "weight": round(sign * conf * 0.4, 3)})

        # Check bigrams
        for i in range(len(words) - 1):
            bigram = f"{words[i]} {words[i+1]}"
            for interr in self.assistant_interrogatives:
                if interr == bigram:
                    chunks.append({"chunk": bigram, "category": "assistant_interrogatives", "weight": round(self.weights["interrogative"], 3)})
                    break
            for idiom in self.peer_social_idioms:
                if idiom == bigram:
                    chunks.append({"chunk": bigram, "category": "peer_social_idioms", "weight": -round(self.weights["peer_idiom_penalty"], 3)})
                    break

        return chunks

    def classify_intent(
        self,
        transcript: str,
        recent_turns: Optional[List[Dict[str, Any]]] = None,
        has_active_task_lease: bool = False,
        **kwargs: Any,
    ) -> IntentClassificationResult:
        """
        Evaluates transcript content and conversational state.
        Returns IntentClassificationResult with device-directed probability.
        """
        clean_text = (transcript or "").strip()
        if not clean_text:
            return IntentClassificationResult(
                score=0.0, intent_type="PEER_CHATTER", actionability=0.0,
                peer_penalty=0.0, is_device_directed=False, explanation="Empty transcript.",
            )

        text_lower = clean_text.lower()
        words = tokenize_words(clean_text)

        features = _extract_features(
            text_lower, words, has_active_task_lease,
            imperatives=self.assistant_imperatives,
            interrogatives=self.assistant_interrogatives,
            peer_vocatives=self.peer_social_vocatives,
            peer_idioms=self.peer_social_idioms,
            learned_keywords=self.learned_keywords,
        )
        base_score, actionability, peer_penalty = _compute_intent_components(features, self.weights)

        # Dynamic statistical scoring (char/word n-grams + tool domain + recent_turns)
        dyn = self.dynamic_model.score(
            clean_text,
            words=words,
            recent_turns=recent_turns,
            has_active_task_lease=has_active_task_lease,
        )

        # Primary zero-keyword multilingual semantic engine (multilingual-e5-small)
        sem = (
            self.semantic_engine.score(
                clean_text,
                recent_turns=recent_turns,
                has_active_task_lease=has_active_task_lease,
            )
            if (self.semantic_mode and self.semantic_engine is not None)
            else None
        )

        if sem is not None and sem.available:
            # Semantic actionability & third-person penalty (no .map dependency)
            actionability = min(
                0.65,
                max(
                    actionability if peer_penalty < 0.25 else 0.0,
                    sem.tool_similarity * 0.70 + max(0.0, sem.proto_margin) * 1.10,
                ),
            )
            if sem.human_dominance >= 0.30 and not features.get("colloquial_vocative_prefix"):
                peer_penalty = max(peer_penalty, round(sem.human_dominance * 0.55, 3))

            explicit_peer_collision = bool(
                (features.get("peer_idiom") or features.get("third_person_narrative") or features.get("peer_vocative"))
                and not features.get("colloquial_vocative_prefix")
                and peer_penalty >= 0.45
            )
            if explicit_peer_collision:
                final_score = min(base_score, 0.45)
            elif sem.human_dominance >= 0.35 and not features.get("colloquial_vocative_prefix"):
                final_score = min(0.45, (sem.ai_probability * 0.75) + (dyn.ai_probability * 0.25))
            else:
                sem_composite = (
                    (sem.ai_probability * 0.78)
                    + (dyn.ai_probability * 0.12)
                    + (sem.tool_similarity * 0.14)
                    + (sem.discourse_coherence * 0.14)
                )
                # Preserve follow-up floor when lease is active and semantic intent is non-human
                floor_score = base_score if (base_score >= 0.50 and peer_penalty < 0.25) else 0.0
                final_score = max(floor_score, min(1.0, sem_composite))

            if dyn.second_person_assistant and peer_penalty < 0.25:
                features["direct_assistant_query"] = 1.0

            is_followup = bool(features.get("followup")) or (
                has_active_task_lease
                and (dyn.discourse_overlap > 0 or sem.discourse_coherence >= 0.30)
                and peer_penalty < 0.25
                and sem.human_dominance < 0.35
            )
            third_person_directed = bool(
                (
                    peer_penalty >= 0.25
                    or sem.human_dominance >= 0.40
                    or features.get("peer_vocative")
                    or features.get("peer_idiom")
                    or features.get("third_person_narrative")
                )
                and not features.get("colloquial_vocative_prefix")
                and peer_penalty >= 0.25
            )
            explanation = (
                f"SemAI={sem.ai_probability:.2f} (Proto={sem.proto_margin:+.2f}, Tool={sem.tool_similarity:.2f}, "
                f"Coh={sem.discourse_coherence:.2f}, Mem={sem.memory_signal:+.2f}), "
                f"PeerPenalty={peer_penalty:.2f}, FollowUpLease={has_active_task_lease}"
            )
        else:
            # Fallback mode when E5 model is unavailable
            if peer_penalty < 0.25:
                dynamic_signal = (
                    (dyn.ai_probability * 0.55)
                    + dyn.tool_domain_boost
                    + dyn.discourse_boost
                    + (0.15 if dyn.second_person_assistant else 0.0)
                )
                final_score = max(base_score, min(1.0, (base_score * 0.60) + (dynamic_signal * 0.40) + (dyn.tool_domain_boost * 0.50) + (dyn.discourse_boost * 0.40)))
            else:
                final_score = base_score

            if dyn.second_person_assistant and peer_penalty < 0.25:
                features["direct_assistant_query"] = 1.0

            is_followup = bool(features.get("followup")) or (has_active_task_lease and dyn.discourse_overlap > 0 and peer_penalty < 0.25)
            third_person_directed = bool(
                (features.get("peer_vocative") or features.get("peer_idiom") or features.get("third_person_narrative"))
                and not features.get("colloquial_vocative_prefix")
                and peer_penalty >= 0.25
            )
            explanation = (
                f"Actionability={actionability:.2f}, PeerPenalty={peer_penalty:.2f}, "
                f"DynAI={dyn.ai_probability:.2f}, ToolHits={dyn.tool_domain_hits}, "
                f"DiscourseOverlap={dyn.discourse_overlap}, FollowUpLease={has_active_task_lease}"
            )

        # Categorize
        if is_followup:
            intent_type = "FOLLOWUP"
        elif final_score >= self.high_threshold:
            intent_type = "ASSISTANT_COMMAND" if actionability >= 0.5 else "ASSISTANT_QUERY"
        elif (features.get("direct_assistant_query") or dyn.second_person_assistant or (sem is not None and sem.available and sem.ai_probability >= 0.60)) and final_score >= 0.55:
            intent_type = "ASSISTANT_QUERY"
        else:
            intent_type = "PEER_CHATTER"

        is_directed = final_score >= 0.55

        return IntentClassificationResult(
            score=round(final_score, 3),
            intent_type=intent_type,
            actionability=round(actionability, 3),
            peer_penalty=round(peer_penalty, 3),
            is_device_directed=is_directed,
            explanation=explanation,
            third_person_directed=third_person_directed,
        )

    evaluate = classify_intent


# ── Adaptive Intent Classifier (Learns from Telemetry) ────────────────────────

_WEIGHT_BOUNDS: Dict[str, Tuple[float, float]] = {
    "imperative_first": (0.25, 0.70),
    "imperative_near": (0.15, 0.55),
    "interrogative": (0.20, 0.55),
    "system_target": (0.15, 0.50),
    "followup": (0.20, 0.60),
    "peer_vocative_penalty": (0.25, 0.60),
    "peer_idiom_penalty": (0.25, 0.65),
    "peer_collision_damping": (0.20, 0.65),
    "actionability_cap": (0.50, 0.85),
    "baseline_score": (0.15, 0.45),
}


def _clamp_weights(weights: Dict[str, float]) -> Dict[str, float]:
    clamped = dict(weights)
    for k, (lo, hi) in _WEIGHT_BOUNDS.items():
        if k in clamped:
            clamped[k] = max(lo, min(hi, float(clamped[k])))
    return clamped


class AdaptiveIntentClassifier(ContentIntentClassifier):
    """
    Self-tuning intent classifier that loads from intent_classifier.map
    and optimizes weights via coordinate descent.
    """

    def __init__(
        self,
        high_confidence_threshold: float = 0.75,
        weights_path: Optional[Path] = None,
        map_path: Optional[Path] = None,
        semantic_mode: bool = True,
        semantic_head_path: Optional[Path] = None,
        semantic_memory_path: Optional[Path] = None,
    ):
        self._weights_path = Path(weights_path) if weights_path else _WEIGHTS_FILE
        learned = self._load_learned_weights()
        super().__init__(
            high_confidence_threshold=high_confidence_threshold,
            weights=learned,
            map_path=map_path,
            semantic_mode=semantic_mode,
            semantic_head_path=semantic_head_path,
            semantic_memory_path=semantic_memory_path,
        )

    def _load_learned_weights(self) -> Optional[Dict[str, float]]:
        """Loads previously learned weights from disk."""
        if self._weights_path.is_file():
            try:
                with open(self._weights_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and "weights" in data:
                    logger.info("Loaded learned intent weights from %s", self._weights_path)
                    return _clamp_weights(data["weights"])
            except Exception as e:
                logger.warning("Could not load learned weights: %s", e)
        return None

    def _save_learned_weights(self, training_samples: int) -> None:
        """Persists learned weights to disk."""
        try:
            self._weights_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._weights_path, "w", encoding="utf-8") as f:
                json.dump({
                    "weights": self.weights,
                    "training_samples": training_samples,
                    "version": "v2",
                }, f, indent=2)
            logger.info("Saved learned intent weights (%d training samples)", training_samples)
        except Exception as e:
            logger.warning("Could not save learned weights: %s", e)

    def train_from_telemetry(self, events: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Trains weights from labeled telemetry events using coordinate descent."""
        labeled = [e for e in events if e.get("user_label") in ("to_ai", "to_human")]
        if len(labeled) < 10:
            return {
                "status": "insufficient_data",
                "labeled_count": len(labeled),
                "minimum_required": 10,
            }

        feature_matrix = []
        targets = []

        for event in labeled:
            text = (event.get("transcript") or "").strip().lower()
            self.dynamic_model.update_online(text, event["user_label"], weight=1.0)
            words = tokenize_words(text)
            meta = event.get("metadata") or {}
            lease = bool(
                event.get("has_active_task_lease")
                or meta.get("lease_active")
                or meta.get("has_active_task_lease", False)
            )
            features = _extract_features(
                text, words, lease,
                imperatives=self.assistant_imperatives,
                interrogatives=self.assistant_interrogatives,
                peer_vocatives=self.peer_social_vocatives,
                peer_idioms=self.peer_social_idioms,
                learned_keywords=self.learned_keywords,
            )
            feature_matrix.append(features)
            targets.append(1.0 if event["user_label"] == "to_ai" else 0.0)

        best_weights = _clamp_weights(dict(self.weights))
        best_loss = self._compute_loss(feature_matrix, targets, best_weights)
        weight_keys = list(_WEIGHT_BOUNDS.keys())

        for pass_idx in range(5):
            step = 0.05 / (1 + pass_idx)
            improved = False
            for key in weight_keys:
                lo, hi = _WEIGHT_BOUNDS[key]
                for direction in (+step, -step):
                    trial = dict(best_weights)
                    trial[key] = max(lo, min(hi, trial[key] + direction))
                    loss = self._compute_loss(feature_matrix, targets, trial)
                    if loss < best_loss:
                        best_loss = loss
                        best_weights = trial
                        improved = True
            if not improved:
                break

        self.weights.update(best_weights)
        self._save_learned_weights(len(labeled))

        sem_res: Dict[str, Any] = {"status": "skipped"}
        if self.semantic_mode and self.semantic_engine is not None:
            sem_res = self.semantic_engine.train_from_events(labeled)

        return {
            "status": "trained",
            "labeled_count": len(labeled),
            "final_loss": round(best_loss, 4),
            "weights": dict(self.weights),
            "semantic_training": sem_res,
        }

    def _compute_loss(
        self,
        feature_matrix: List[Dict[str, float]],
        targets: List[float],
        weights: Dict[str, float],
    ) -> float:
        total_loss = 0.0
        for features, target in zip(feature_matrix, targets):
            score = _compute_raw_score(features, weights)

            error = (score - target) ** 2
            if target == 0.0 and score >= 0.75:
                error *= 2.0
            total_loss += error

        return total_loss / max(1, len(targets))


__all__ = [
    "ContentIntentClassifier",
    "AdaptiveIntentClassifier",
    "IntentClassificationResult",
    "_extract_features",
    "_load_or_create_map",
    "_CANONICAL_MAP_PATH",
]
