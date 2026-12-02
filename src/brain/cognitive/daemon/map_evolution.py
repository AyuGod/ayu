"""
src/brain/cognitive/daemon/map_evolution.py
═══════════════════════════════════════════════════════════════════════════════
Autonomous Cognitive Taxonomy Evolution Engine.
Detects running applications and active documents outside `app.map`, formats a
compact JSON payload, consults Gemini Live / Gemini LLM to categorize the entity,
safely updates `app.map` atomically, and logs all evolutionary mutations.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import queue
import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from brain.cognitive.core.config import get_cognitive_config

logger = logging.getLogger("brain.cognitive.daemon.map_evolution")


def _default_evolution_log() -> Path:
    return get_cognitive_config().data_dir / "logs" / "app_map_evolution.log"


def _default_evolution_jsonl() -> Path:
    return get_cognitive_config().data_dir / "logs" / "app_map_updates.jsonl"


DEFAULT_EVOLUTION_LOG = _default_evolution_log()
DEFAULT_EVOLUTION_JSONL = _default_evolution_jsonl()


@dataclass
class UnmappedAppPayload:
    """Compact JSON structure representing an unknown application or document."""
    process_name: str
    window_title: str
    class_name: str = ""
    active_document: str = ""
    description: str = ""
    company: str = ""
    detected_category: str = "GENERAL"
    detected_confidence: float = 0.0
    available_categories: List[str] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)

    def to_json_dict(self) -> Dict[str, Any]:
        return {
            "event": "UNMAPPED_APP_DETECTED",
            "process_name": self.process_name,
            "window_title": self.window_title,
            "class_name": self.class_name,
            "active_document": self.active_document,
            "description": self.description,
            "company": self.company,
            "detected_category": self.detected_category,
            "detected_confidence": round(self.detected_confidence, 3),
            "available_categories": self.available_categories,
            "timestamp": datetime.datetime.fromtimestamp(self.timestamp).isoformat(),
        }


@dataclass
class LLMMapDecision:
    """Structured decision returned by Gemini on how to update app.map."""
    category: str
    target_field: str = "keyword_category_map"
    key: str = ""
    value: str = ""
    suggested_concepts: List[str] = field(default_factory=list)
    suggested_extensions: List[str] = field(default_factory=list)
    reasoning: str = ""
    provider: str = "gemini"


def is_outside_map(profile_dict: Dict[str, Any], app_map: Dict[str, Any]) -> bool:
    """
    Evaluates whether a profiled application or window is outside the current app.map.
    Criteria:
      1. Executable is not explicitly defined in keyword_category_map.
      2. Classified category is GENERAL (fallback) OR confidence is low (< 0.55).
      3. Not an empty, desktop or system tray background noise window.
    """
    proc = (profile_dict.get("process_name") or "").lower().strip()
    if not proc or proc in ("desktop", "explorer.exe", "shellexperiencehost.exe", "lockapp.exe"):
        # Skip desktop canvas and core OS shell windows
        title = (profile_dict.get("title") or "").strip()
        if not title or title.lower() in ("desktop", "program manager", "windows input experience"):
            return False

    kw_map = app_map.get("keyword_category_map", {})
    proc_no_ext = proc.removesuffix(".exe")

    # Already mapped directly
    if proc in kw_map or proc_no_ext in kw_map:
        return False

    category = profile_dict.get("category", "GENERAL")
    confidence = float(profile_dict.get("confidence", 0.0))
    tags = profile_dict.get("tags", [])

    # If categorized as fallback GENERAL or low confidence
    if category == "GENERAL" or confidence < 0.55:
        return True

    # If category exists but has no concept or direct matches (only class fallback)
    meaningful_tags = [t for t in tags if t not in ("direct_kw_match", "content_ext_match")]
    if not meaningful_tags and confidence < 0.70:
        return True

    return False


def build_unmapped_payload(profile_dict: Dict[str, Any], app_map: Dict[str, Any]) -> UnmappedAppPayload:
    """Constructs a compact JSON payload from an unmapped application profile."""
    categories = list(app_map.get("categories", {}).keys())
    return UnmappedAppPayload(
        process_name=profile_dict.get("process_name", ""),
        window_title=profile_dict.get("title", ""),
        class_name=profile_dict.get("class_name", ""),
        active_document=profile_dict.get("active_document", ""),
        description=profile_dict.get("description", ""),
        company=profile_dict.get("company", ""),
        detected_category=profile_dict.get("category", "GENERAL"),
        detected_confidence=float(profile_dict.get("confidence", 0.0)),
        available_categories=categories,
        timestamp=time.time(),
    )


CANDIDATE_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-flash-latest",
]


def query_gemini_for_map_decision(
    payload: UnmappedAppPayload,
    api_key: Optional[str] = None,
    model_name: Optional[str] = None,
) -> Optional[LLMMapDecision]:
    """
    Queries Gemini using the official google-genai SDK to classify the unknown
    application and decide exact mutations for app.map.
    Uses model fallback across available fast Flash models.
    """
    effective_key = api_key
    if not effective_key:
        for mod_name in ("src.speech.gemini", "speech.gemini"):
            try:
                mod = __import__(mod_name, fromlist=["get_gemini_api_key"])
                effective_key = mod.get_gemini_api_key()
                if effective_key:
                    break
            except Exception:
                continue
        if not effective_key:
            effective_key = os.environ.get("GEMINI_API_KEY_MAIN") or os.environ.get("GEMINI_API_KEY")

    if not effective_key:
        logger.warning("[MapEvolution] No Gemini API key available; skipping live LLM query.")
        return None

    try:
        from google import genai
        from google.genai import types as gtypes

        client = genai.Client(api_key=effective_key)

        prompt = f"""You are the A.Y.U. Cognitive Engine Taxonomy Classifier.
An application or window was detected on the user's desktop that is currently UNMAPPED in `app.map`.
Analyze the telemetry metadata and decide which existing category this application belongs to.

Input Application Telemetry (JSON):
{json.dumps(payload.to_json_dict(), indent=2)}

Available Categories:
- DEVELOPMENT: Software development, code editors, compilers, IDEs, terminals, git, database tooling.
- COMMUNICATION: Video calls, voice meetings, messaging, chat, email, collaboration hubs.
- BROWSER: Web browsers, internet research portals, web navigation.
- PRODUCTIVITY: Office docs, spreadsheets, presentations, note-taking, markdown, PDF readers.
- RESEARCH: Scientific analysis, academic literature, bioinformatics, chemistry, databases (NCBI/PDB).
- CREATIVE: Graphic design, 3D modeling, photo editing, video editing, music production/DAW.
- MEDIA: Music players, streaming video, audio playback, podcast apps.
- GAMING: Video games, gaming platforms, game launchers, emulation.
- SYSTEM: OS utilities, task manager, control panel, driver tools, file managers.
- SENSITIVE: Password managers, auth authenticators, crypto wallets, banking, credential vaults.

Instructions:
1. Select the single best matching category from the available list.
2. Provide the key to add into `keyword_category_map` (usually `{payload.process_name.lower()}`).
3. Provide 1 to 4 short lowercase concept keywords to add to that category's concepts.
4. If the active document has a file extension (e.g. `.blend`, `.sketch`), suggest it under `suggested_extensions`.
5. Return ONLY a strict JSON object with NO markdown formatting, matching this exact schema:

{{
  "category": "CATEGORY_NAME",
  "key": "{payload.process_name.lower()}",
  "suggested_concepts": ["concept1", "concept2"],
  "suggested_extensions": [".ext"],
  "reasoning": "Brief explanation of why this belongs to this category."
}}
"""

        models_to_try = [model_name] if model_name else CANDIDATE_MODELS
        last_err = None

        for m in models_to_try:
            try:
                response = client.models.generate_content(
                    model=m,
                    contents=prompt,
                    config=gtypes.GenerateContentConfig(
                        temperature=0.1,
                        response_mime_type="application/json",
                    ),
                )

                resp_text = (response.text or "").strip()
                if resp_text.startswith("```"):
                    resp_text = re.sub(r"^```(?:json)?\s*", "", resp_text)
                    resp_text = re.sub(r"\s*```$", "", resp_text)

                data = json.loads(resp_text)
                cat = str(data.get("category", "")).upper().strip()

                if cat not in payload.available_categories and cat not in (
                    "DEVELOPMENT", "COMMUNICATION", "BROWSER", "PRODUCTIVITY",
                    "RESEARCH", "CREATIVE", "MEDIA", "GAMING", "SYSTEM", "SENSITIVE",
                ):
                    logger.warning("[MapEvolution] Gemini suggested unknown category: %s", cat)
                    continue

                key = str(data.get("key", payload.process_name.lower())).strip().lower()
                concepts = [str(c).strip().lower() for c in data.get("suggested_concepts", []) if c]
                extensions = [str(e).strip().lower() for e in data.get("suggested_extensions", []) if e]
                reasoning = str(data.get("reasoning", "")).strip()

                return LLMMapDecision(
                    category=cat,
                    target_field="keyword_category_map",
                    key=key,
                    value=cat,
                    suggested_concepts=concepts,
                    suggested_extensions=extensions,
                    reasoning=reasoning,
                    provider=f"Google Gemini ({m})",
                )
            except Exception as e:
                last_err = e
                logger.debug("[MapEvolution] Model %s failed: %s, trying next candidate...", m, e)

        logger.error("[MapEvolution] All candidate models failed. Last error: %s", last_err)
        return None

    except Exception as e:
        logger.error("[MapEvolution] Error querying Gemini for map decision: %s", e)
        return None


_DEFAULT_APP_MAP_PATH: Path = Path(__file__).resolve().parent / "app.map"


def apply_decision_to_app_map(
    decision: LLMMapDecision,
    app_map_path: Optional[Path] = None,
) -> Tuple[bool, List[str]]:
    """
    Safely mutates `app.map` on disk using the LLM's structured decision.
    Adds key to keyword_category_map and appends unique concepts/extensions.
    Returns (success: bool, changes_made: List[str]).
    """
    target_path: Path = app_map_path if app_map_path is not None else _DEFAULT_APP_MAP_PATH

    if not target_path.is_file():
        logger.error("[MapEvolution] Target app.map not found at %s", target_path)
        return False, []

    changes: List[str] = []

    try:
        raw_text = target_path.read_text(encoding="utf-8")
        clean_lines = []
        for line in raw_text.splitlines():
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("#"):
                continue
            clean_lines.append(line)
        map_data = json.loads("\n".join(clean_lines))

        # 1. Update keyword_category_map
        kw_map = map_data.setdefault("keyword_category_map", {})
        norm_key = decision.key.lower().strip()
        if norm_key and kw_map.get(norm_key) != decision.category:
            kw_map[norm_key] = decision.category
            changes.append(f"keyword_category_map['{norm_key}'] = '{decision.category}'")

        # Also map without .exe if applicable
        if norm_key.endswith(".exe"):
            short_key = norm_key[:-4]
            if short_key and short_key not in kw_map:
                kw_map[short_key] = decision.category
                changes.append(f"keyword_category_map['{short_key}'] = '{decision.category}'")

        # 2. Append concepts under category
        cat_data = map_data.get("categories", {}).get(decision.category)
        if cat_data is not None:
            existing_concepts: List[str] = cat_data.setdefault("concepts", [])
            concept_set = {c.lower() for c in existing_concepts}
            added_concepts = []
            for sc in decision.suggested_concepts:
                sc_clean = sc.strip().lower()
                if sc_clean and sc_clean not in concept_set:
                    existing_concepts.append(sc_clean)
                    concept_set.add(sc_clean)
                    added_concepts.append(sc_clean)
            if added_concepts:
                changes.append(f"categories['{decision.category}']['concepts'] += {added_concepts}")

        # 3. Append file extensions under content_detection
        if decision.suggested_extensions:
            cd = map_data.setdefault("content_detection", {})
            fe = cd.setdefault("file_extensions", {})
            cat_key = next(
                (k for k in fe.keys() if k.lower() == decision.category.lower()),
                decision.category.lower(),
            )
            existing_exts: List[str] = fe.setdefault(cat_key, [])
            ext_set = {e.lower() for e in existing_exts}
            added_exts = []
            for ext in decision.suggested_extensions:
                clean_ext = ext.strip().lower()
                if not clean_ext.startswith("."):
                    clean_ext = f".{clean_ext}"
                if clean_ext and clean_ext not in ext_set:
                    existing_exts.append(clean_ext)
                    ext_set.add(clean_ext)
                    added_exts.append(clean_ext)
            if added_exts:
                changes.append(f"content_detection['file_extensions']['{cat_key}'] += {added_exts}")

        if not changes:
            return True, ["No new changes needed; app.map was already up-to-date."]

        # Atomic write back to app.map
        out_json = json.dumps(map_data, indent=2, ensure_ascii=False)
        temp_dir = target_path.parent
        with tempfile.NamedTemporaryFile("w", dir=temp_dir, delete=False, encoding="utf-8") as tf:
            tf.write(out_json)
            temp_name = tf.name

        os.replace(temp_name, target_path)
        logger.info("[MapEvolution] Successfully evolved app.map with %d changes.", len(changes))
        return True, changes

    except Exception as e:
        logger.error("[MapEvolution] Failed to apply decision to app.map: %s", e)
        return False, [f"Error: {e}"]


def log_map_evolution_event(
    payload: UnmappedAppPayload,
    decision: LLMMapDecision,
    changes_made: List[str],
    log_file: Optional[Path] = None,
    jsonl_file: Optional[Path] = None,
) -> None:
    """
    Writes a persistent human-readable audit record and machine-readable JSONL entry.
    """
    target_log = log_file or _default_evolution_log()
    target_jsonl = jsonl_file or _default_evolution_jsonl()

    now_dt = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 1. Human-readable evolution log block
    changes_fmt = "\n".join(f"    • {c}" for c in changes_made) or "    • None"
    doc_str = f" (Doc: {payload.active_document})" if payload.active_document else ""

    log_entry = f"""
╔══════════════════════════════════════════════════════════════════════════════╗
║  A.Y.U. COGNITIVE APP.MAP EVOLUTION AUDIT                                    ║
║  Timestamp: {now_dt:<64} ║
╚══════════════════════════════════════════════════════════════════════════════╝
  Trigger App:     {payload.process_name}{doc_str}
  Window Title:    {payload.window_title}
  Previous State:  Category: {payload.detected_category} (Confidence: {payload.detected_confidence:.2f})
  LLM Decision:    Category: {decision.category}
  LLM Provider:    {decision.provider}
  LLM Reasoning:   {decision.reasoning}
  Mutations to app.map:
{changes_fmt}
════════════════════════════════════════════════════════════════════════════════
"""

    try:
        target_log.parent.mkdir(parents=True, exist_ok=True)
        with open(target_log, "a", encoding="utf-8") as f:
            f.write(log_entry)
    except Exception as e:
        logger.warning("[MapEvolution] Failed to write to evolution log file: %s", e)

    # 2. Machine-readable JSONL record
    jsonl_record = {
        "timestamp": datetime.datetime.now().isoformat(),
        "event": "APP_MAP_EVOLUTION_MUTATION",
        "trigger": payload.to_json_dict(),
        "decision": {
            "category": decision.category,
            "key": decision.key,
            "suggested_concepts": decision.suggested_concepts,
            "suggested_extensions": decision.suggested_extensions,
            "reasoning": decision.reasoning,
            "provider": decision.provider,
        },
        "changes_made": changes_made,
    }

    try:
        with open(target_jsonl, "a", encoding="utf-8") as f:
            f.write(json.dumps(jsonl_record) + "\n")
    except Exception as e:
        logger.warning("[MapEvolution] Failed to write to evolution jsonl file: %s", e)

    # 3. Log to Cognitive Watcher if available
    try:
        from brain.cognitive.watcher import get_cognitive_watcher
        watcher = get_cognitive_watcher()
        watcher.log("APP_MAP_EVOLVED", {
            "app": payload.process_name,
            "new_category": decision.category,
            "provider": decision.provider,
            "changes_count": len(changes_made),
        })
    except Exception:
        pass


class MapEvolutionWorker:
    """
    Non-blocking background worker managing the ingestion, rate-limiting,
    Gemini querying, and mutation pipeline for unmapped desktop applications.
    """

    def __init__(
        self,
        app_map_path: Optional[Path] = None,
        poll_interval_s: float = 1.0,
    ):
        self.app_map_path: Path = app_map_path if app_map_path is not None else _DEFAULT_APP_MAP_PATH
        self.poll_interval = poll_interval_s
        self._queue: queue.Queue[UnmappedAppPayload] = queue.Queue(maxsize=100)
        self._seen_processes: Set[str] = set()
        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Starts the background evolution worker thread."""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(
                target=self._worker_loop,
                daemon=True,
                name="AYU-Map-Evolution-Worker",
            )
            self._thread.start()
            logger.info("[MapEvolution] Worker started in background.")

    def stop(self) -> None:
        """Stops the worker thread."""
        with self._lock:
            self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        logger.info("[MapEvolution] Worker stopped.")

    def submit_unmapped_app(self, profile_dict: Dict[str, Any], app_map: Dict[str, Any]) -> bool:
        """
        Thread-safe ingestion endpoint. Checks if the app is outside the map and
        submits it to the queue if not already evaluated in this session.
        """
        proc = (profile_dict.get("process_name") or "").lower().strip()
        if not proc:
            return False

        with self._lock:
            if proc in self._seen_processes:
                return False

            if not is_outside_map(profile_dict, app_map):
                return False

            self._seen_processes.add(proc)

        payload = build_unmapped_payload(profile_dict, app_map)
        try:
            self._queue.put_nowait(payload)
            logger.info("[MapEvolution] Enqueued unmapped app for Gemini classification: %s", proc)
            return True
        except queue.Full:
            logger.warning("[MapEvolution] Queue full; dropped unmapped app: %s", proc)
            return False

    def process_sync(self, payload: UnmappedAppPayload) -> Tuple[bool, Optional[LLMMapDecision], List[str]]:
        """
        Synchronous execution pipeline for testing or immediate evaluation.
        """
        decision = query_gemini_for_map_decision(payload)
        if not decision:
            return False, None, ["Failed to obtain decision from Gemini."]

        success, changes = apply_decision_to_app_map(decision, self.app_map_path)
        if success:
            log_map_evolution_event(payload, decision, changes)

        return success, decision, changes

    def _worker_loop(self) -> None:
        """Background consumption loop."""
        while self._running:
            try:
                payload = self._queue.get(timeout=self.poll_interval)
            except queue.Empty:
                continue

            try:
                self.process_sync(payload)
            except Exception as e:
                logger.error("[MapEvolution] Error processing unmapped app payload: %s", e)
            finally:
                self._queue.task_done()


# Global singleton worker instance
_WORKER_INSTANCE: Optional[MapEvolutionWorker] = None
_WORKER_LOCK = threading.Lock()


def get_map_evolution_worker() -> MapEvolutionWorker:
    """Returns the process-wide MapEvolutionWorker singleton."""
    global _WORKER_INSTANCE
    with _WORKER_LOCK:
        if _WORKER_INSTANCE is None:
            _WORKER_INSTANCE = MapEvolutionWorker()
            _WORKER_INSTANCE.start()
        return _WORKER_INSTANCE
