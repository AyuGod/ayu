# mgc/providers/openrouter_provider.py
"""OpenRouter AI Provider for MGC Gateway."""

from __future__ import annotations

import httpx

from .base import BaseAIProvider


class OpenRouterProvider(BaseAIProvider):
    name = "openrouter"
    default_model = "google/gemini-2.0-flash-001"

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 400,
        temperature: float = 0.1,
    ) -> str:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "https://github.com/mgc-gateway",
            "X-Title": "MGC Gateway",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices", [])
            if choices:
                return choices[0].get("message", {}).get("content", "")
            return ""

