"""
Comprehensive Unit and Integration Tests for Universal Multi-Provider Subsystem.

Tests:
1. Catalog provider discovery and instantiation
2. Normalized data contracts (NormalizedToolCall, NormalizedLLMResponse)
3. CircuitBreaker failure tracking (401, 402, 429, 5xx) and cooldown recovery
4. OpenAICompatibleProvider tool calling and response normalization
5. Gemini native schema converter and turn alternation
6. Router cascade and dynamic failover on credit exhaustion
7. DevAgent integration with multi-provider routing
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure src is on sys.path
_TEST_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _TEST_DIR.parent
_SRC = _PROJECT_ROOT / "src"
for _p in (_SRC, _PROJECT_ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from providers.base import (
    BaseLLMProvider,
    NormalizedLLMResponse,
    NormalizedToolCall,
    OpenAICompatibleProvider,
    ProviderHealth,
    read_env_var,
)
from providers.catalog import (
    CATALOG_PROVIDERS,
    GeminiProvider,
    GroqProvider,
    OpenAIProvider,
    OpenRouterProvider,
    get_catalog_provider,
    list_catalog_provider_names,
)
from providers.catalog.gemini import _convert_schema_to_gemini
from providers.circuit_breaker import (
    CircuitBreaker,
    ProviderState,
    get_circuit_breaker,
)
from routers.llm_router import (
    DEFAULT_CASCADE_ORDER,
    ProviderRegistry,
    dispatch_llm_completion,
    get_provider_registry,
)


class TestProviderCatalogDiscovery(unittest.TestCase):
    """Verifies that all major LLM providers are registered and instantiable."""

    def test_catalog_providers_present(self):
        names = list_catalog_provider_names()
        expected = {
            "gemini", "groq", "openrouter", "openai", "deepseek", "edenai",
            "anthropic", "mistral", "together", "xai", "perplexity",
            "cohere", "ollama",
        }
        self.assertTrue(expected.issubset(set(names)))

    def test_instantiate_catalog_providers(self):
        for name in list_catalog_provider_names():
            provider = get_catalog_provider(name)
            self.assertIsNotNone(provider, f"Failed instantiating {name}")
            self.assertIsInstance(provider, BaseLLMProvider)
            self.assertEqual(provider.name, name)
            self.assertTrue(len(provider.default_models) > 0)


class TestNormalizedDataContracts(unittest.TestCase):
    """Verifies standard response data models and backward-compatibility interfaces."""

    def test_normalized_tool_call_dual_access(self):
        tc = NormalizedToolCall(
            id="call_123",
            name="read_file",
            arguments='{"path": "foo.py"}',
        )
        # Direct attributes
        self.assertEqual(tc.id, "call_123")
        self.assertEqual(tc.name, "read_file")
        self.assertEqual(tc.arguments, '{"path": "foo.py"}')

        # Backward-compatible OpenAI .function attribute
        self.assertEqual(tc.function.name, "read_file")
        self.assertEqual(tc.function.arguments, '{"path": "foo.py"}')

    def test_normalized_llm_response(self):
        res = NormalizedLLMResponse(
            content="Task analysis complete.",
            tool_calls=[
                NormalizedToolCall(id="c1", name="write_file", arguments='{"path": "a.txt", "content": "hi"}')
            ],
            provider_name="groq",
            model_name="llama-3.3-70b-versatile",
            finish_reason="tool_calls",
            latency_ms=120.5,
        )
        self.assertTrue(res.has_tool_calls)
        self.assertEqual(len(res.tool_calls), 1)
        self.assertEqual(res.provider_name, "groq")
        self.assertEqual(res.model_name, "llama-3.3-70b-versatile")


class TestCircuitBreaker(unittest.TestCase):
    """Verifies fault isolation, permanent tripping on 401/402, and cooldown windows."""

    def setUp(self):
        self.cb = CircuitBreaker(
            rate_limit_cooldown_seconds=0.2,
            server_error_cooldown_seconds=0.2,
            max_consecutive_transient_failures=2,
        )

    def test_initial_availability(self):
        self.assertTrue(self.cb.is_available("groq"))
        self.assertTrue(self.cb.is_available("gemini"))

    def test_permanent_trip_on_401_invalid_key(self):
        self.cb.record_failure("test_prov", "401 Unauthorized: Invalid API key", status_code=401)
        self.assertFalse(self.cb.is_available("test_prov"))
        self.assertIn("Invalid API credentials", self.cb.get_reason("test_prov"))

    def test_permanent_trip_on_402_credits_exhausted(self):
        self.cb.record_failure("test_prov", "402 Payment Required: Insufficient balance", status_code=402)
        self.assertFalse(self.cb.is_available("test_prov"))
        self.assertIn("Credit balance exhausted", self.cb.get_reason("test_prov"))

    def test_transient_cooldown_on_429_rate_limit(self):
        self.cb.record_failure("test_prov", "429 Too Many Requests", status_code=429)
        # Immediately unavailable
        self.assertFalse(self.cb.is_available("test_prov"))
        self.assertIn("Rate limit", self.cb.get_reason("test_prov"))

        # After cooldown duration expires, transitions back to available (half-open)
        time.sleep(0.25)
        self.assertTrue(self.cb.is_available("test_prov"))

    def test_consecutive_transient_failures(self):
        # 1st failure: still available
        self.cb.record_failure("test_prov", "503 Service Unavailable")
        self.assertTrue(self.cb.is_available("test_prov"))

        # 2nd failure (threshold reached): trips cooldown
        self.cb.record_failure("test_prov", "503 Service Unavailable")
        self.assertFalse(self.cb.is_available("test_prov"))

        # Success resets counter
        time.sleep(0.25)
        self.cb.record_success("test_prov")
        self.assertTrue(self.cb.is_available("test_prov"))


class TestGeminiNativeAdapter(unittest.TestCase):
    """Verifies Google Gemini schema conversion and turn alternation."""

    def test_schema_conversion_uppercase(self):
        schema = {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "file path"},
                "count": {"type": "integer"},
                "nested": {
                    "type": "object",
                    "properties": {
                        "flag": {"type": "boolean"}
                    }
                }
            },
            "required": ["path"]
        }
        converted = _convert_schema_to_gemini(schema)
        self.assertEqual(converted["type"], "OBJECT")
        self.assertEqual(converted["properties"]["path"]["type"], "STRING")
        self.assertEqual(converted["properties"]["count"]["type"], "INTEGER")
        self.assertEqual(converted["properties"]["nested"]["type"], "OBJECT")
        self.assertEqual(converted["properties"]["nested"]["properties"]["flag"]["type"], "BOOLEAN")

    def test_gemini_gemma_fallback_model_roster(self):
        gemini = GeminiProvider()
        self.assertEqual(gemini.fallback_model, "gemma-4-31b-it")
        self.assertIn("gemma-4-31b-it", gemini.default_models)
        self.assertIn("gemma-4-31b-it", gemini.escalation_models)
        self.assertEqual(gemini.normalize_model("gemma 4 31b"), "gemma-4-31b-it")
        self.assertEqual(gemini.normalize_model("gemma-4-31b"), "gemma-4-31b-it")
        self.assertEqual(gemini.normalize_model("gemma 4 31b it"), "gemma-4-31b-it")

    def test_gemini_api_key_isolation_between_catalog_and_main_ayu(self):
        from speech.gemini import get_gemini_api_key
        from speech.frontend_engine import resolve_gemini_api_key

        test_env = {
            "GEMINI_API_KEY_MAIN": "ayu_live_session_super_secret_key",
            "GEMINI_API_KEY": "react_catalog_provider_key",
        }
        with patch.dict(os.environ, test_env, clear=False):
            # 1. Catalog Gemini provider must strictly use GEMINI_API_KEY
            gemini = GeminiProvider()
            self.assertEqual(gemini.get_api_key(), "react_catalog_provider_key")

            # 2. Main AYU must prioritize GEMINI_API_KEY_MAIN
            self.assertEqual(get_gemini_api_key(refresh=True), "ayu_live_session_super_secret_key")
            self.assertEqual(resolve_gemini_api_key(), "ayu_live_session_super_secret_key")

    def test_gemini_complete_fallback_to_gemma(self):
        gemini = GeminiProvider()
        mock_client = MagicMock()

        mock_res = MagicMock()
        mock_res.candidates = [MagicMock()]
        mock_res.candidates[0].content.parts = [
            MagicMock(text="Response from Gemma 4 31B", thought=False, function_call=None)
        ]
        mock_res.candidates[0].finish_reason = "stop"
        mock_res.function_calls = []

        def _mock_generate_content(model, contents, config):
            if model == "gemini-3.8-flash":
                raise RuntimeError("429 Resource Exhausted: Rate limit reached for flash")
            elif model == "gemma-4-31b-it":
                return mock_res
            raise ValueError(f"Unexpected model called: {model}")

        mock_client.models.generate_content.side_effect = _mock_generate_content
        gemini._client = mock_client

        loop = asyncio.new_event_loop()
        try:
            resp = loop.run_until_complete(
                gemini.complete([{"role": "user", "content": "Execute reasoning task"}])
            )
            self.assertEqual(resp.model_name, "gemma-4-31b-it")
            self.assertEqual(resp.content, "Response from Gemma 4 31B")
        finally:
            loop.close()


class TestProviderRouterFailover(unittest.IsolatedAsyncioTestCase):
    """Verifies that the router automatically cascades to the next provider on failure."""

    async def test_automatic_failover_on_credit_exhaustion(self):
        # Mock Provider A (e.g. openrouter) that fails with 402
        provider_a = MagicMock(spec=BaseLLMProvider)
        provider_a.name = "mock_exhausted"
        provider_a.is_configured.return_value = True
        provider_a.default_models = ["model-a"]
        provider_a.escalation_models = ["model-a"]

        async def _fail_complete(*args, **kwargs):
            raise RuntimeError("402 Payment Required: Your account balance is $0.00")
        provider_a.complete = AsyncMock(side_effect=_fail_complete)

        # Mock Provider B (e.g. gemini) that succeeds
        provider_b = MagicMock(spec=BaseLLMProvider)
        provider_b.name = "mock_healthy"
        provider_b.is_configured.return_value = True
        provider_b.default_models = ["model-b"]
        provider_b.escalation_models = ["model-b"]

        async def _success_complete(*args, **kwargs):
            return NormalizedLLMResponse(
                content="[GOAL_ACHIEVED] Successfully executed through fallback provider.",
                tool_calls=[],
                provider_name="mock_healthy",
                model_name="model-b",
            )
        provider_b.complete = AsyncMock(side_effect=_success_complete)

        # Register mock providers into registry
        registry = ProviderRegistry()
        breaker = registry.breaker
        breaker.reset()

        with patch.object(registry, "get_active_providers", return_value=[provider_a, provider_b]):
            with patch("routers.llm_router.get_provider_registry", return_value=registry):
                response = await dispatch_llm_completion(
                    messages=[{"role": "user", "content": "Test failover"}],
                )

                self.assertEqual(response.provider_name, "mock_healthy")
                self.assertIn("[GOAL_ACHIEVED]", response.content)

                # Verify provider A was permanently tripped by CircuitBreaker
                self.assertFalse(breaker.is_available("mock_exhausted"))
                self.assertIn("Credit balance exhausted", breaker.get_reason("mock_exhausted"))

    def test_providers_package_exports_router(self):
        import providers
        import routers.llm_router as new_router
        self.assertIs(providers.dispatch_llm_completion, new_router.dispatch_llm_completion)
        self.assertIs(providers.get_provider_registry, new_router.get_provider_registry)
        self.assertIs(providers.ProviderRegistry, new_router.ProviderRegistry)


class TestDevAgentMultiProviderIntegration(unittest.IsolatedAsyncioTestCase):
    """Verifies that DevAgent completes an autonomous loop using the multi-provider router."""

    async def test_react_agent_runs_with_mock_provider(self):
        from helpers.agent import DevAgent

        temp_dir = Path(tempfile.mkdtemp(prefix="ayu_react_test_"))
        try:
            agent = DevAgent(workspace_root=temp_dir, max_turns=3)

            # Mock dispatch_llm_completion to return a tool call on turn 1, then finish on turn 2
            responses = [
                NormalizedLLMResponse(
                    content="Let me write a file first.",
                    tool_calls=[
                        NormalizedToolCall(
                            id="call_w1",
                            name="write_file",
                            arguments=json.dumps({"path": str(temp_dir / "out.txt"), "content": "hello providers!"}),
                        )
                    ],
                    provider_name="mock_test",
                    model_name="test-model",
                ),
                NormalizedLLMResponse(
                    content="[GOAL_ACHIEVED] The file was successfully written and verified.",
                    tool_calls=[],
                    provider_name="mock_test",
                    model_name="test-model",
                ),
            ]

            call_count = 0
            async def _mock_dispatch(*args, **kwargs):
                nonlocal call_count
                res = responses[min(call_count, len(responses) - 1)]
                call_count += 1
                return res

            with patch("helpers.agent.core.autonomous_runner.dispatch_llm_completion", side_effect=_mock_dispatch):
                # Ensure active providers check passes
                with patch.object(agent.registry, "get_active_providers", return_value=[MagicMock()]):
                    result = await agent.run("Create out.txt with hello providers!")

                    self.assertTrue(result["success"])
                    self.assertIn("The file was successfully written and verified.", result["summary"])
                    self.assertEqual(result["turns"], 2)

                    # Verify physical file was written to disk by dispatcher
                    created_file = temp_dir / "out.txt"
                    self.assertTrue(created_file.exists())
                    self.assertEqual(created_file.read_text(encoding="utf-8"), "hello providers!")
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
