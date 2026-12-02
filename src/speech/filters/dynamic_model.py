"""
src/speech/filters/dynamic_model.py
═══════════════════════════════════════════════════════════════════════════════
Dynamic Non-Regex Addressee Classification Model for A.Y.U.

Replaces brittle substring/regex rules with a sub-millisecond statistical
and contextual model in pure NumPy:
1. Boundary-padded character n-grams + whole-word unigrams/bigrams
   (e.g. standalone '<que>' never collides with '<request>').
2. Laplace-smoothed Multinomial Naive Bayes log-likelihood scoring, trained
   from curated bilingual exemplars + explicit user feedback only.
3. Dynamic Tool-Domain Awareness: automatically indexes active tool names and
   descriptions from the runtime tool registry so domain vocabulary (e.g.
   'dronzer', 'devices', 'api', 'terminal', 'logs') is recognized dynamically.
4. Multi-turn Discourse Continuity: measures semantic token overlap against
   recent conversation turns and assistant prompts.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import math
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple


_STOPWORDS: Set[str] = {
    "the", "is", "a", "an", "and", "or", "in", "on", "at", "to", "for", "of",
    "with", "by", "from", "up", "about", "into", "over", "after", "it", "this",
    "that", "these", "those", "my", "your", "his", "her", "their", "our", "me",
    "you", "him", "us", "them", "i", "we", "he", "she", "they", "be", "am",
    "are", "was", "were", "been", "being", "have", "has", "had", "do", "does",
    "did", "will", "would", "could", "should", "may", "might", "not", "no",
    "yes", "so", "if", "then", "than", "as", "but", "hai", "hain", "tha",
    "thi", "ko", "se", "mein", "par", "ke", "ki", "ka", "aur", "ya", "toh",
    "ye", "wo", "woh", "ab", "kab", "jab", "bhi", "na", "haan", "nahi",
}

_SECOND_PERSON_PRONOUNS: Set[str] = {
    "you", "your", "yours", "yourself", "tum", "aap", "tumhara", "aapka",
    "तुम", "आप", "तुम्हें", "आपको", "तुम्हारा", "आपका", "तेरा",
}
_ASSISTANT_VERBS: Set[str] = {
    "check", "find", "locate", "search", "open", "launch", "run", "start",
    "stop", "kill", "close", "show", "tell", "read", "write", "edit",
    "modify", "create", "delete", "remove", "update", "switch", "enable",
    "disable", "turn", "set", "clear", "reset", "calculate", "summarize",
    "explain", "help", "fix", "debug", "inspect", "verify", "test", "try",
    "look", "use", "retry", "redo", "apply", "hear", "see", "know", "do",
    "dekho", "batao", "bata", "kholo", "chalao", "dhundo", "dhoondho", "samjhao",
    "देखो", "बताओ", "खोलो", "चलाओ", "ढूँढो", "ढूंढो", "बंद", "समझाओ", "चेक",
}

_SEED_AI_EXEMPLARS: Tuple[str, ...] = (
    "can you check why it is rejecting unauthorized request to api devices",
    "check for unauthorized request",
    "check again",
    "can you see the online devices",
    "find the file memory.py on the drive",
    "open terminal and run the tests",
    "show me the server logs",
    "explain this error in the code",
    "what can you do",
    "can you hear me",
    "who are you",
    "hey gemini check the status",
    "hey ayu read this file",
    "where is config.py",
    "try again in capital letter",
    "dekho kya hua test mein",
    "kya tumhe screen dikh raha hai",
    "status batao system ka",
    "please inspect the terminal output",
    "recall what we did earlier",
)

_SEED_HUMAN_EXEMPLARS: Tuple[str, ...] = (
    "bhai kal milte chai peene",
    "chachu aa gaye ghar pe",
    "did you eat lunch yet",
    "mom is dinner ready",
    "oye sun na kya scene hai",
    "tune dekha wo movie kal raat",
    "arey yaar card sahi hai dekh na",
    "bro where are you going tonight",
    "khana khaya kya tune",
    "paani le aana bhai",
    "on a call right now talk later",
    "call pe hu baad mein baat karte",
    "sharmaji kal aayenge shaam ko",
    "tu bata kya chal raha hai aajkal",
    "papa ko phone kar dena",
    "dude let us go get pizza",
    "भाई पानी ले आना",
    "क्या हो गया मेरे भाई को",
    "उसने क्या गलती की थी",
    "मम्मी खाना दे दो",
    "अरे सुन ना क्या बात है",
)


def tokenize_words(text: str) -> List[str]:
    """
    Unicode-safe word tokenizer without regex keyword matching.
    Splits on whitespace/punctuation while preserving dotted/hyphenated
    technical identifiers (e.g. 'memory.py', 'vivo_1915', 'api-v2').
    """
    if not text:
        return []
    tokens: List[str] = []
    buf: List[str] = []
    lower = text.lower()
    for ch in lower:
        cat = unicodedata.category(ch)
        if ch.isalnum() or ch in ("_", "-", ".") or cat.startswith(("L", "N", "M")):
            buf.append(ch)
        else:
            if buf:
                tok = "".join(buf).strip(".-_")
                if tok:
                    tokens.append(tok)
                buf.clear()
    if buf:
        tok = "".join(buf).strip(".-_")
        if tok:
            tokens.append(tok)
    return tokens


def contains_phrase_tokens(words: Sequence[str], phrase: str) -> bool:
    """Exact token-sequence match (never matches inside larger words)."""
    phrase_tokens = tokenize_words(phrase)
    if not phrase_tokens or not words or len(phrase_tokens) > len(words):
        return False
    n = len(phrase_tokens)
    for i in range(len(words) - n + 1):
        if list(words[i : i + n]) == phrase_tokens:
            return True
    return False


def extract_ngrams(words: Sequence[str]) -> Counter:
    """
    Extracts weighted word unigrams, word bigrams, and boundary-padded
    character 3/4-grams so subwords never leak across word boundaries.
    """
    feats: Counter = Counter()
    for w in words:
        feats[f"w:{w}"] += 2.0
        if len(w) >= 2:
            padded = f"<{w}>"
            for size in (3, 4):
                if len(padded) >= size:
                    for i in range(len(padded) - size + 1):
                        gram = padded[i : i + size]
                        is_boundary = gram.startswith("<") or gram.endswith(">")
                        feats[f"c:{gram}"] += 0.8 if is_boundary else 0.35
    for i in range(len(words) - 1):
        feats[f"bg:{words[i]}_{words[i + 1]}"] += 2.5
    return feats


@dataclass
class DynamicSemanticScore:
    ai_probability: float
    tool_domain_boost: float
    discourse_boost: float
    second_person_assistant: bool
    tool_domain_hits: int
    discourse_overlap: int


class DynamicAddresseeModel:
    """
    Sub-millisecond Multinomial Naive Bayes + Tool-Domain + Discourse Context scorer.
    """

    def __init__(self, smoothing: float = 1.0) -> None:
        self.smoothing = float(smoothing)
        self._ai_counts: Dict[str, float] = {}
        self._human_counts: Dict[str, float] = {}
        self._ai_total: float = 0.0
        self._human_total: float = 0.0
        self._ai_docs: int = 0
        self._human_docs: int = 0
        self._vocab: Set[str] = set()
        self._tool_domain_tokens: Set[str] = {
            "api", "server", "device", "devices", "terminal", "logs", "log",
            "file", "folder", "directory", "memory", "shell", "script", "code",
            "error", "request", "unauthorized", "status", "process", "system",
            "screen", "camera", "network", "cpu", "ram", "battery", "git",
        }
        self._fit_seed_exemplars()

    def _fit_seed_exemplars(self) -> None:
        for text in _SEED_AI_EXEMPLARS:
            self.update_online(text, "to_ai", weight=1.0)
        for text in _SEED_HUMAN_EXEMPLARS:
            self.update_online(text, "to_human", weight=1.0)

    def register_tool_declarations(self, declarations: Sequence[Dict[str, Any]]) -> None:
        """Dynamically indexes words from currently active tools/plugins."""
        extracted: Set[str] = set()
        for decl in declarations or ():
            if not isinstance(decl, dict):
                continue
            name = str(decl.get("name", "") or "")
            desc = str(decl.get("description", "") or "")
            for tok in tokenize_words(name.replace("_", " ") + " " + desc):
                if len(tok) >= 3 and tok not in _STOPWORDS:
                    extracted.add(tok)
        if extracted:
            self._tool_domain_tokens.update(extracted)

    def update_online(self, transcript: str, label: str, weight: float = 1.0) -> None:
        """Incrementally updates Naive Bayes token counts from verified labels."""
        if label not in ("to_ai", "to_human"):
            return
        words = tokenize_words(transcript)
        if not words:
            return
        feats = extract_ngrams(words)
        if label == "to_ai":
            self._ai_docs += 1
            for k, v in feats.items():
                inc = v * weight
                self._ai_counts[k] = self._ai_counts.get(k, 0.0) + inc
                self._ai_total += inc
                self._vocab.add(k)
        else:
            self._human_docs += 1
            for k, v in feats.items():
                inc = v * weight
                self._human_counts[k] = self._human_counts.get(k, 0.0) + inc
                self._human_total += inc
                self._vocab.add(k)

    def reset_to_seeds(self) -> None:
        self._ai_counts.clear()
        self._human_counts.clear()
        self._ai_total = 0.0
        self._human_total = 0.0
        self._ai_docs = 0
        self._human_docs = 0
        self._vocab.clear()
        self._fit_seed_exemplars()

    def score(
        self,
        transcript: str,
        words: Optional[Sequence[str]] = None,
        recent_turns: Optional[Sequence[Dict[str, Any]]] = None,
        has_active_task_lease: bool = False,
    ) -> DynamicSemanticScore:
        toks = list(words) if words is not None else tokenize_words(transcript)
        if not toks:
            return DynamicSemanticScore(
                ai_probability=0.5,
                tool_domain_boost=0.0,
                discourse_boost=0.0,
                second_person_assistant=False,
                tool_domain_hits=0,
                discourse_overlap=0,
            )

        feats = extract_ngrams(toks)
        vocab_size = max(1, len(self._vocab))
        alpha = self.smoothing

        total_docs = max(1, self._ai_docs + self._human_docs)
        log_ai = math.log((self._ai_docs + 1.0) / (total_docs + 2.0))
        log_human = math.log((self._human_docs + 1.0) / (total_docs + 2.0))

        denom_ai = self._ai_total + alpha * vocab_size
        denom_human = self._human_total + alpha * vocab_size

        for feat, val in feats.items():
            if feat not in self._vocab:
                continue
            p_ai = (self._ai_counts.get(feat, 0.0) + alpha) / denom_ai
            p_hm = (self._human_counts.get(feat, 0.0) + alpha) / denom_human
            log_ai += val * math.log(p_ai)
            log_human += val * math.log(p_hm)

        # Temperature-damped softmax so extreme lengths don't saturate to 0.0/1.0
        diff = max(-12.0, min(12.0, (log_ai - log_human) * 0.35))
        ai_prob = 1.0 / (1.0 + math.exp(-diff))

        tok_set = set(toks)
        # Dynamic tool-domain match
        tool_hits = sum(
            1
            for t in tok_set
            if t in self._tool_domain_tokens or ("." in t and len(t) >= 4) or "/" in t or "\\" in t
        )
        tool_boost = min(0.25, tool_hits * 0.09)

        # Second-person assistant pragmatics (e.g. "you" + assistant action/question)
        has_2nd = bool(tok_set & _SECOND_PERSON_PRONOUNS)
        has_action = bool(tok_set & _ASSISTANT_VERBS)
        is_question = "?" in (transcript or "")
        second_person_assistant = has_2nd and (has_action or is_question)

        # Multi-turn discourse continuity against recent_turns
        discourse_overlap = 0
        discourse_boost = 0.0
        if recent_turns:
            recent_tokens: Set[str] = set()
            last_assistant_asked = False
            recent_list = list(recent_turns)[-3:]
            for idx, turn in enumerate(recent_list):
                t_text = str(turn.get("text") or turn.get("content") or "")
                for rt in tokenize_words(t_text):
                    if len(rt) >= 3 and rt not in _STOPWORDS:
                        recent_tokens.add(rt)
                if idx == len(recent_list) - 1 and turn.get("role") == "assistant":
                    if "?" in t_text or "assist" in t_text.lower() or "help" in t_text.lower():
                        last_assistant_asked = True

            content_toks = {t for t in tok_set if len(t) >= 3 and t not in _STOPWORDS}
            discourse_overlap = len(content_toks & recent_tokens)
            if discourse_overlap > 0:
                discourse_boost += min(0.18, discourse_overlap * 0.07)
            if last_assistant_asked and (has_active_task_lease or len(toks) <= 8):
                discourse_boost += 0.12

        return DynamicSemanticScore(
            ai_probability=round(ai_prob, 4),
            tool_domain_boost=round(tool_boost, 4),
            discourse_boost=round(min(0.25, discourse_boost), 4),
            second_person_assistant=second_person_assistant,
            tool_domain_hits=tool_hits,
            discourse_overlap=discourse_overlap,
        )


__all__ = [
    "DynamicAddresseeModel",
    "DynamicSemanticScore",
    "tokenize_words",
    "contains_phrase_tokens",
]

