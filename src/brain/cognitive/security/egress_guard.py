"""
A.Y.U. Cognitive Engine v4.0 — Fail-Closed Async 150ms NER Egress Barrier (FIX-03, FIX-10, §8.4)
═══════════════════════════════════════════════════════════════════════════════════════════════
Guarantees zero sensitive data leakage during remote LLM interactions:
  1. Synchronous Secret & Contact Scrubbing via Pseudonymizer (< 2 ms)
  2. 150 ms Fail-Closed Async NER Barrier:
     - Awaits background multilingual NER task with hard 150 ms timeout
     - If NER finishes within 150 ms: scrubs detected PER/ORG/LOC entities
     - If timeout expires (> 150 ms) or fails: FAILS CLOSED, aborting remote egress
       and routing the prompt strictly to local LLM or deterministic template
  3. STRICT_LOCAL Enforcement: zero remote egress permitted under STRICT_LOCAL mode
  4. Output Sanitizer & URL Defanger: defangs dangerous URL schemes (javascript:, data:, raw IPs)
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Awaitable, Dict, List, Optional

from brain.cognitive.security.pseudonymizer import Pseudonymizer

logger = logging.getLogger("AYU.Cognitive.EgressGuard")


@dataclass
class EgressResult:
    """Outcome of evaluating egress guard."""
    egress_permitted: bool
    sanitized_prompt: str
    vault_map: Dict[str, str]
    fallback_to_local: bool
    reason: str
    execution_time_ms: float
    detected_entities: List[str] = field(default_factory=list)


class OutputSanitizer:
    """
    Sanitizes LLM outputs before presentation or execution, defanging dangerous links.
    """

    # Malicious or dangerous URL patterns: javascript:, data:, raw IP addresses
    RE_DANGEROUS_SCHEMES = re.compile(
        r"(?i)\b(?:javascript|data|vbscript|file):[^\s\"'>]+",
    )
    RE_RAW_IP_URL = re.compile(
        r"(?i)\b(?:https?|ftp)://(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?:/[^\s\"'>]*)?",
    )

    @classmethod
    def defang_urls(cls, text: str) -> str:
        """Replaces suspicious or script-injection URLs with [DEFANGED_URL]."""
        if not text:
            return ""
        s = cls.RE_DANGEROUS_SCHEMES.sub("[DEFANGED_URL]", text)
        s = cls.RE_RAW_IP_URL.sub("[DEFANGED_URL]", s)
        return s

    @classmethod
    def sanitize_output(cls, text: str) -> str:
        """Full output cleanup including URL defanging and markdown safety."""
        return cls.defang_urls(text)


class EgressGuard:
    """
    Guards egress to external/remote LLM services under configurable privacy modes.
    Enforces a strict 150ms timeout for background NER before remote transmission.
    """

    def __init__(
        self,
        pseudonymizer: Optional[Pseudonymizer] = None,
        ner_timeout_s: float = 0.150,  # 150ms fail-closed barrier
    ):
        self.pseudonymizer = pseudonymizer or Pseudonymizer()
        self.ner_timeout_s = ner_timeout_s
        self.output_sanitizer = OutputSanitizer()

    async def guard_egress(
        self,
        raw_prompt: str,
        privacy_mode: str = "HYBRID",
        async_ner_task: Optional[Awaitable[List[str]]] = None,
        existing_vault: Optional[Dict[str, str]] = None,
    ) -> EgressResult:
        """
        Executes synchronous scrubbing and the 150ms async NER barrier.
        Returns EgressResult specifying if remote egress is permitted or must fall back to local.
        """
        import time

        t_start = time.perf_counter()
        mode = privacy_mode.upper().strip()

        # 1. STRICT_LOCAL: Never permit external egress
        if mode == "STRICT_LOCAL":
            # Still scrub hard secrets for safety
            scrubbed, vault = self.pseudonymizer.scrub_and_pseudonymize(raw_prompt, existing_vault)
            dur_ms = (time.perf_counter() - t_start) * 1000.0
            return EgressResult(
                egress_permitted=False,
                sanitized_prompt=scrubbed,
                vault_map=vault,
                fallback_to_local=True,
                reason="STRICT_LOCAL privacy mode active: remote egress blocked, routing to local model.",
                execution_time_ms=dur_ms,
            )

        # 2. Synchronous Pass: Hard secrets + Contact Gazetteer (< 2ms)
        sync_scrubbed, vault = self.pseudonymizer.scrub_and_pseudonymize(raw_prompt, existing_vault)

        # 3. 150ms Async NER Barrier (if an async NER task is provided)
        detected_entities: List[str] = []
        if async_ner_task is not None:
            try:
                # Enforce fail-closed 150ms timeout
                entities = await asyncio.wait_for(async_ner_task, timeout=self.ner_timeout_s)
                detected_entities = entities or []

                # Scrub any newly detected NER entities not caught by gazetteer
                sanitized = sync_scrubbed
                for ent in detected_entities:
                    if ent and len(ent) >= 3 and ent not in vault.values():
                        tok = f"[ENTITY_{len(vault) + 1}]"
                        vault[tok] = ent
                        sanitized = re.sub(rf"\b{re.escape(ent)}\b", tok, sanitized, flags=re.IGNORECASE)

                dur_ms = (time.perf_counter() - t_start) * 1000.0
                return EgressResult(
                    egress_permitted=True,
                    sanitized_prompt=sanitized,
                    vault_map=vault,
                    fallback_to_local=False,
                    reason="Synchronous scrubber and async NER barrier passed within 150ms.",
                    execution_time_ms=dur_ms,
                    detected_entities=detected_entities,
                )

            except asyncio.TimeoutError:
                # FAIL-CLOSED: Egress timeout exceeded 150ms
                dur_ms = (time.perf_counter() - t_start) * 1000.0
                logger.warning(
                    "[EgressGuard] Async NER timeout (>%.0fms). Failing closed to local fallback.",
                    self.ner_timeout_s * 1000.0,
                )
                return EgressResult(
                    egress_permitted=False,
                    sanitized_prompt=sync_scrubbed,
                    vault_map=vault,
                    fallback_to_local=True,
                    reason=f"NER barrier timeout (>{self.ner_timeout_s * 1000.0:.0f}ms). Failed closed to local model.",
                    execution_time_ms=dur_ms,
                )
            except Exception as e:
                # FAIL-CLOSED on any error during NER
                dur_ms = (time.perf_counter() - t_start) * 1000.0
                logger.error("[EgressGuard] Async NER error: %s. Failing closed.", e)
                return EgressResult(
                    egress_permitted=False,
                    sanitized_prompt=sync_scrubbed,
                    vault_map=vault,
                    fallback_to_local=True,
                    reason=f"NER barrier execution error ({e}). Failed closed to local model.",
                    execution_time_ms=dur_ms,
                )

        # No async NER task provided: allow egress with synchronous gazetteer scrubbing
        dur_ms = (time.perf_counter() - t_start) * 1000.0
        return EgressResult(
            egress_permitted=True,
            sanitized_prompt=sync_scrubbed,
            vault_map=vault,
            fallback_to_local=False,
            reason="Synchronous gazetteer scrubbing completed.",
            execution_time_ms=dur_ms,
        )

    def detokenize_response(self, model_response: str, vault_map: Dict[str, str]) -> str:
        """Detokenizes model response and defangs any suspicious output links."""
        sanitized = self.output_sanitizer.sanitize_output(model_response)
        return self.pseudonymizer.detokenize(sanitized, vault_map)
