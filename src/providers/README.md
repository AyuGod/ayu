# AYU Universal Multi-Provider Subsystem

A production-grade, vendor-agnostic LLM orchestration layer with automatic multi-API failover, circuit breaker fault isolation, and unified tool calling.

---

## Architecture Overview

```
src/
├── routers/
│   ├── __init__.py          # Central routers subsystem
│   └── llm_router.py        # Priority cascade router: dispatch_llm_completion()
├── providers/
│   ├── base.py              # BaseLLMProvider, NormalizedLLMResponse, OpenAICompatibleProvider
│   ├── circuit_breaker.py   # Circuit breaker with 0ms in-memory availability checks
│   ├── health_monitor.py    # Async parallel pings, diagnostics, and latency measurement
│   ├── __init__.py          # Public package interface re-exporting llm_router
│   └── catalog/             # Modular provider implementations (16 adapters)
│       ├── anthropic.py     # Native Anthropic Messages SDK (Claude)
│       ├── cloudflare.py    # Cloudflare Workers AI
│       ├── cohere.py        # Native Cohere Command V2 Chat API
│       ├── deepseek.py      # Direct DeepSeek API (deepseek-chat, reasoner)
│       ├── edenai.py        # Eden AI V3 Multi-Model Aggregator
│       ├── gemini.py        # Native Google GenAI SDK
│       ├── groq.py          # Groq LPU Ultra-Low Latency Inference
│       ├── mistral.py       # Direct Mistral AI API (mistral-large, codestral)
│       ├── ollama.py        # Local Offline Models (Ollama, vLLM, LMStudio)
│       ├── openai.py        # Direct OpenAI API (GPT-4o, o3-mini)
│       ├── openrouter.py    # OpenRouter Multi-Model Aggregator
│       ├── perplexity.py    # Perplexity Sonar Search
│       ├── subq.py          # Subquadratic (SubQ) API (subq-savant-1.5)
│       ├── together.py      # Together AI Open-Source Cloud
│       ├── vercel.py        # Vercel AI Gateway Multi-Model Aggregator
│       └── xai.py           # xAI Grok API
```

---

## Configuration via `.env`

You can configure any combination of the following providers in your `.env` file:

```env
# Priority Order (comma-separated list of catalog names)
LLM_PROVIDER_ORDER=subq,groq,openrouter,gemini,openai,deepseek

# API Keys
SUBQ_API_KEY=...
GROQ_API_KEY=gsk_...
OPENROUTER_API_KEY=sk-or-v1-...
VERCEL_API_KEY=...
GEMINI_API_KEY=AIzaSy...
OPENAI_API_KEY=sk-proj-...
DEEPSEEK_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
MISTRAL_API_KEY=...
TOGETHER_API_KEY=...
XAI_API_KEY=...
PERPLEXITY_API_KEY=...
COHERE_API_KEY=...

# Local Inference (Optional)
OLLAMA_BASE_URL=http://localhost:11434/v1
```

---

## Circuit Breaker Behavior

- **HTTP 401 (Invalid Key)**: Permanently disables the provider for the active session.
- **HTTP 402 (Credits Exhausted)**: Permanently disables the provider for the active session and immediately cascades to the next active provider.
- **HTTP 429 (Rate Limit)**: Places the provider in a 60-second cooldown window, temporarily bypassing it.
- **HTTP 5xx (Server Error)**: After 3 consecutive server failures, places the provider in a 30-second cooldown.

---

## Usage Example

```python
from providers import dispatch_llm_completion

response = await dispatch_llm_completion(
    messages=[
        {"role": "system", "content": "You are AYU ReAct Agent."},
        {"role": "user", "content": "Inspect current repository structure."},
    ],
    tools=active_tools,
    max_tokens=600,
    temperature=0.2,
)

print(response.content)
for tc in response.tool_calls:
    print(f"Tool action: {tc.name} with args {tc.arguments}")
```

