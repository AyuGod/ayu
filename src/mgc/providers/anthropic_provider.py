# mgc/providers/anthropic_provider.py
"""Anthropic Claude AI Provider for MGC Gateway."""

from __future__ import annotations

import httpx

from .base import BaseAIProvider


class AnthropicProvider(BaseAIProvider):
    name = "anthropic"
    default_model = "claude-3-5-haiku-20241022"

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 400,
        temperature: float = 0.1,
    ) -> str:
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            # Extract text from content blocks
            blocks = data.get("content", [])
            for block in blocks:
                if block.get("type") == "text":
                    return block.get("text", "")
            return ""

