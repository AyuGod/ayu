"""
src/helpers/ai/learning/doubt_clarifier.py
═══════════════════════════════════════════════════════════════════════════════
Universal Multilingual Spoken Doubt & Disambiguation Engine for A.Y.U.
Translates technical ambiguity into context-aware spoken questions in ANY language.

Architecture:
- Pluggable LocalePack Registry (supports English, Hinglish, Hindi, Spanish, French, German + custom).
- Extensible via register_locale() without altering core logic.
- Dynamic entity vocabulary and acoustic path sanitization.
- Clean fallback chain: Requested Locale -> Configured Default -> English.
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from helpers.ai.learning.grounding_resolver import GroundingDecision, GroundingResult
from helpers.ai.learning.mistake_vault import MistakeVault

logger = logging.getLogger("AYU.Helpers.AI.Learning.DoubtClarifier")


@dataclass
class EntityVocab:
    noun: str
    noun_plural: str
    verb: str
    pronoun: str = "which"


@dataclass
class LocalePack:
    code: str
    name: str
    single_suggestion: str
    multiple_choices: str
    conjunction: str
    vocabulary: Dict[str, EntityVocab] = field(default_factory=dict)

    def get_vocab(self, entity_type: str) -> EntityVocab:
        clean = (entity_type or "").lower().strip()
        if clean in self.vocabulary:
            return self.vocabulary[clean]
        
        derived_noun = clean.replace("_", " ").split()[-1] if clean else "item"
        return EntityVocab(
            noun=derived_noun,
            noun_plural=f"{derived_noun}s",
            verb="use",
            pronoun="which",
        )


@dataclass
class ClarificationPrompt:
    spoken_text: str
    original_target: str
    suggested_target: str
    candidates: List[Tuple[str, float]]
    entity_type: str
    language: str


# ── Acoustic Cleaners ─────────────────────────────────────────────────────────

def clean_acoustic_name(raw_name: str) -> str:
    """Strips path prefixes, URLs, and executables into natural spoken names."""
    if not raw_name:
        return ""
    text = raw_name.strip()
    if "/" in text or "\\" in text:
        text = Path(text).name or text
    if text.lower().endswith((".exe", ".bat", ".cmd", ".sh")):
        text = text.rsplit(".", 1)[0]
    return text.strip()


def join_natural_list(items: List[str], conjunction: str = "and") -> str:
    """Joins candidate names with the locale's natural conjunction."""
    clean_items = [f"'{clean_acoustic_name(x)}'" for x in items if x]
    if not clean_items:
        return ""
    if len(clean_items) == 1:
        return clean_items[0]
    if len(clean_items) == 2:
        return f"{clean_items[0]} {conjunction} {clean_items[1]}"
    return f"{', '.join(clean_items[:-1])}, {conjunction} {clean_items[-1]}"


# ── Built-in Multilingual Locale Packs ────────────────────────────────────────

def _build_default_locales() -> Dict[str, LocalePack]:
    """Initializes standard international locale packs."""
    return {
        # 1. English
        "en": LocalePack(
            code="en",
            name="English",
            single_suggestion="I couldn't find '{orig}', but I found '{sugg}'. Did you mean this {noun}?",
            multiple_choices="I found {count} matching {noun_plural}: {options}. Which one would you like to {verb}?",
            conjunction="and",
            vocabulary={
                "directory": EntityVocab(noun="folder", noun_plural="folders", verb="search in", pronoun="which one"),
                "file": EntityVocab(noun="file", noun_plural="files", verb="open", pronoun="which one"),
                "app": EntityVocab(noun="application", noun_plural="applications", verb="launch", pronoun="which one"),
                "contact": EntityVocab(noun="contact", noun_plural="contacts", verb="contact", pronoun="who"),
                "device": EntityVocab(noun="device", noun_plural="devices", verb="switch to", pronoun="which one"),
                "command": EntityVocab(noun="command", noun_plural="commands", verb="run", pronoun="which one"),
            },
        ),

        # 2. Hinglish (Conversational South Asian Voice)
        "hi-en": LocalePack(
            code="hi-en",
            name="Hinglish",
            single_suggestion="Mujhe '{orig}' nahi mila, par '{sugg}' mila hai. Kya aap isi {noun} ko {verb} karna chahte hain?",
            multiple_choices="Mujhe {noun} ke {count} options mile hain: {options}. Aap {pronoun} {verb} karna chahte hain?",
            conjunction="aur",
            vocabulary={
                "directory": EntityVocab(noun="folder", noun_plural="folders", verb="check", pronoun="kisme"),
                "file": EntityVocab(noun="file", noun_plural="files", verb="open", pronoun="kisko"),
                "app": EntityVocab(noun="app", noun_plural="apps", verb="launch", pronoun="kisko"),
                "contact": EntityVocab(noun="contact", noun_plural="contacts", verb="message/call", pronoun="kisko"),
                "device": EntityVocab(noun="device", noun_plural="devices", verb="switch", pronoun="kisme"),
                "command": EntityVocab(noun="command", noun_plural="commands", verb="run", pronoun="kise"),
            },
        ),

        # 3. Hindi (Devanagari)
        "hi": LocalePack(
            code="hi",
            name="Hindi",
            single_suggestion="मुझे '{orig}' नहीं मिला, लेकिन '{sugg}' मिला है। क्या आप इसी {noun} को {verb} करना चाहते हैं?",
            multiple_choices="मुझे {noun} के {count} विकल्प मिले हैं: {options}। आप {pronoun} {verb} करना चाहते हैं?",
            conjunction="और",
            vocabulary={
                "directory": EntityVocab(noun="फ़ोल्डर", noun_plural="फ़ोल्डरों", verb="चेक", pronoun="किसमें"),
                "file": EntityVocab(noun="फ़ाइल", noun_plural="फ़ाइलों", verb="ओपन", pronoun="किसे"),
                "app": EntityVocab(noun="ऐप", noun_plural="ऐप्स", verb="लॉन्च", pronoun="किसे"),
                "contact": EntityVocab(noun="संपर्क", noun_plural="संपर्कों", verb="संपर्क", pronoun="किसको"),
                "device": EntityVocab(noun="डिवाइस", noun_plural="डिवाइसों", verb="स्विच", pronoun="किसे"),
                "command": EntityVocab(noun="कमांड", noun_plural="कमांड्स", verb="रन", pronoun="किसे"),
            },
        ),

        # 4. Spanish
        "es": LocalePack(
            code="es",
            name="Español",
            single_suggestion="No pude encontrar '{orig}', pero encontré '{sugg}'. ¿Te referías a este {noun}?",
            multiple_choices="Encontré {count} {noun_plural} coincidentes: {options}. ¿Cuál le gustaría {verb}?",
            conjunction="y",
            vocabulary={
                "directory": EntityVocab(noun="carpeta", noun_plural="carpetas", verb="buscar", pronoun="cuál"),
                "file": EntityVocab(noun="archivo", noun_plural="archivos", verb="abrir", pronoun="cuál"),
                "app": EntityVocab(noun="aplicación", noun_plural="aplicaciones", verb="abrir", pronoun="cuál"),
                "contact": EntityVocab(noun="contacto", noun_plural="contactos", verb="contactar", pronoun="a quién"),
                "device": EntityVocab(noun="dispositivo", noun_plural="dispositivos", verb="conectar", pronoun="cuál"),
                "command": EntityVocab(noun="comando", noun_plural="comandos", verb="ejecutar", pronoun="cuál"),
            },
        ),

        # 5. French
        "fr": LocalePack(
            code="fr",
            name="Français",
            single_suggestion="Je n'ai pas trouvé '{orig}', mais j'ai trouvé '{sugg}'. Vouliez-vous dire ce {noun}?",
            multiple_choices="J'ai trouvé {count} {noun_plural} correspondants: {options}. Lequel souhaitez-vous {verb}?",
            conjunction="et",
            vocabulary={
                "directory": EntityVocab(noun="dossier", noun_plural="dossiers", verb="parcourir", pronoun="lequel"),
                "file": EntityVocab(noun="fichier", noun_plural="fichiers", verb="ouvrir", pronoun="lequel"),
                "app": EntityVocab(noun="application", noun_plural="applications", verb="lancer", pronoun="laquelle"),
                "contact": EntityVocab(noun="contact", noun_plural="contacts", verb="joindre", pronoun="qui"),
                "device": EntityVocab(noun="appareil", noun_plural="appareils", verb="connecter", pronoun="lequel"),
                "command": EntityVocab(noun="commande", noun_plural="commandes", verb="exécuter", pronoun="laquelle"),
            },
        ),

        # 6. German
        "de": LocalePack(
            code="de",
            name="Deutsch",
            single_suggestion="Ich konnte '{orig}' nicht finden, aber ich habe '{sugg}' gefunden. Meinten Sie diesen {noun}?",
            multiple_choices="Ich habe {count} passende {noun_plural} gefunden: {options}. Welches möchten Sie {verb}?",
            conjunction="und",
            vocabulary={
                "directory": EntityVocab(noun="Ordner", noun_plural="Ordner", verb="durchsuchen", pronoun="welchen"),
                "file": EntityVocab(noun="Datei", noun_plural="Dateien", verb="öffnen", pronoun="welche"),
                "app": EntityVocab(noun="Anwendung", noun_plural="Anwendungen", verb="starten", pronoun="welche"),
                "contact": EntityVocab(noun="Kontakt", noun_plural="Kontakte", verb="kontaktieren", pronoun="wen"),
                "device": EntityVocab(noun="Gerät", noun_plural="Geräte", verb="wechseln", pronoun="welches"),
                "command": EntityVocab(noun="Befehl", noun_plural="Befehle", verb="ausführen", pronoun="welchen"),
            },
        ),
    }


# ── Dynamic Multilingual Locale Registry ──────────────────────────────────────

class LocaleRegistry:
    """Manages international locale packs with dynamic registration."""

    def __init__(self):
        self._locales = _build_default_locales()

    def register_locale(self, code: str, pack: LocalePack) -> None:
        """Dynamically registers or updates a language pack."""
        self._locales[code.lower().strip()] = pack

    def resolve(self, code: str) -> LocalePack:
        """
        Resolves locale code with aliases (e.g. 'hinglish' -> 'hi-en', 'es-ES' -> 'es').
        Falls back to English if locale is unknown.
        """
        c = (code or "hi-en").lower().strip()
        
        if c in self._locales:
            return self._locales[c]

        aliases = {
            "hinglish": "hi-en",
            "hindi": "hi",
            "english": "en",
            "spanish": "es",
            "español": "es",
            "french": "fr",
            "français": "fr",
            "german": "de",
            "deutsch": "de",
        }
        if c in aliases:
            return self._locales[aliases[c]]

        prefix = c.split("-")[0].split("_")[0]
        if prefix in self._locales:
            return self._locales[prefix]

        return self._locales["en"]


# ── Universal Doubt Clarifier Engine ──────────────────────────────────────────

class DoubtClarifier:
    """Universal, multilingual spoken clarification question generator."""

    def __init__(
        self,
        vault: Optional[MistakeVault] = None,
        registry: Optional[LocaleRegistry] = None,
        cluster_delta: float = 0.12,
        max_spoken_options: int = 3,
    ):
        self.vault = vault or MistakeVault()
        self.registry = registry or LocaleRegistry()
        self.cluster_delta = cluster_delta
        self.max_spoken_options = max_spoken_options

    def generate_prompt(
        self,
        grounding: GroundingResult,
        language: str = "hi-en",
    ) -> ClarificationPrompt:
        """Synthesizes a natural, grammatical spoken question in any supported language."""
        locale = self.registry.resolve(language)
        orig = grounding.original_target
        resolved = grounding.resolved_target
        etype = grounding.entity_type
        cands = grounding.candidates or []

        vocab = locale.get_vocab(etype)

        top_cluster: List[str] = []
        if cands:
            top_score = cands[0][1]
            for cand_path, score in cands[:self.max_spoken_options]:
                if abs(top_score - score) <= self.cluster_delta:
                    top_cluster.append(cand_path)

        if len(top_cluster) >= 2:
            options_text = join_natural_list(top_cluster, conjunction=locale.conjunction)
            spoken = locale.multiple_choices.format(
                count=len(top_cluster),
                noun=vocab.noun,
                noun_plural=vocab.noun_plural,
                options=options_text,
                verb=vocab.verb,
                pronoun=vocab.pronoun,
            )
        else:
            orig_clean = clean_acoustic_name(orig)
            sugg_clean = clean_acoustic_name(resolved)
            spoken = locale.single_suggestion.format(
                orig=orig_clean,
                sugg=sugg_clean,
                noun=vocab.noun,
                verb=vocab.verb,
            )

        return ClarificationPrompt(
            spoken_text=spoken,
            original_target=orig,
            suggested_target=resolved,
            candidates=cands,
            entity_type=etype,
            language=locale.code,
        )

    def resolve_with_user_answer(
        self,
        raw_alias: str,
        confirmed_target: str,
        entity_type: str,
        description: str = "Confirmed via universal spoken doubt clarification",
    ) -> str:
        """Promotes user confirmation into learning.db with 1.0 confidence."""
        self.vault.record_alias(
            raw_alias=raw_alias,
            canonical_value=confirmed_target,
            entity_type=entity_type,
            source="USER_CLARIFIED",
            confidence=1.0,
            description=description,
        )
        logger.info(
            "[DoubtClarifier] Confirmed alias dynamically vaccinated: '%s' -> '%s' (type=%s)",
            raw_alias, confirmed_target, entity_type
        )
        return confirmed_target

