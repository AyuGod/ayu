from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def test_fault_taxonomy_classifications() -> None:
    from routers.fault_taxonomy import FaultCategory, classify_provider_fault

    f1 = classify_provider_fault(RuntimeError("429 upstream rate limit exceeded"), provider_name="openrouter")
    assert f1.category == FaultCategory.RATE_LIMIT_UPSTREAM
    assert f1.should_fallback_model is True
    assert f1.poison_provider_key is False

    f2 = classify_provider_fault(RuntimeError("maximum context length exceeded (prompt is too long)"))
    assert f2.category == FaultCategory.CONTEXT_OVERFLOW
    assert f2.should_compress is True

    f3 = classify_provider_fault(RuntimeError("llama.cpp grammar does not support pattern"))
    assert f3.category == FaultCategory.GRAMMAR_PATTERN_REJECTED
    assert f3.should_repair_payload is True

    f4 = classify_provider_fault(RuntimeError("Error 402: insufficient credits"))
    assert f4.category == FaultCategory.BILLING_EXHAUSTED
    assert f4.poison_provider_key is True


def test_payload_repair_engine_repairs_in_place() -> None:
    from routers.fault_taxonomy import FaultCategory, FaultClassification
    from routers.payload_repair import PayloadRepairEngine, RepairAttemptState, close_dangling_tool_calls

    state = RepairAttemptState()

    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "user", "content": "there"},
    ]
    assert PayloadRepairEngine.repair_for_classification(
        FaultClassification(category=FaultCategory.ROLE_ALTERNATION),
        messages=msgs,
        tools=None,
        state=state,
    )
    assert len(msgs) == 1
    assert msgs[0]["content"] == "hi\n\nthere"
    # One-shot guard prevents repeating
    assert not PayloadRepairEngine.repair_for_classification(
        FaultClassification(category=FaultCategory.ROLE_ALTERNATION),
        messages=msgs,
        tools=None,
        state=state,
    )

    tools = [{"name": "t", "parameters": {"type": "object", "properties": {"x": {"type": "string", "pattern": "^a+$"}}}}]
    assert PayloadRepairEngine.repair_for_classification(
        FaultClassification(category=FaultCategory.GRAMMAR_PATTERN_REJECTED),
        messages=msgs,
        tools=tools,
        state=state,
    )
    assert "pattern" not in tools[0]["parameters"]["properties"]["x"]

    dangling = [
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "function": {"name": "read_file", "arguments": "{}"}}]},
    ]
    assert close_dangling_tool_calls(dangling) is True
    assert len(dangling) == 2
    assert dangling[1]["role"] == "tool"
    assert dangling[1]["tool_call_id"] == "call_1"


def test_llm_router_repairs_payload_without_poisoning_breaker() -> None:
    from routers.llm_router import dispatch_llm_completion

    calls = {"n": 0}

    async def _fake_complete(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("roles must alternate")
        return SimpleNamespace(content="ok", tool_calls=[], usage_tokens={"total_tokens": 10}, finish_reason="stop")

    fake_provider = SimpleNamespace(
        name="fake_prov",
        default_models=["m1"],
        escalation_models=["m1"],
        complete=_fake_complete,
    )
    fake_breaker = MagicMock()
    fake_breaker.is_available.return_value = True
    fake_registry = MagicMock()
    fake_registry.breaker = fake_breaker
    fake_registry.get_active_providers.return_value = [fake_provider]

    with patch("routers.llm_router.get_provider_registry", return_value=fake_registry):
        resp = asyncio.run(
            dispatch_llm_completion(
                messages=[{"role": "user", "content": "a"}, {"role": "user", "content": "b"}],
                enable_prompt_cache=False,
            )
        )

    assert resp.content == "ok"
    assert calls["n"] == 2
    fake_breaker.record_failure.assert_not_called()
    fake_breaker.record_success.assert_called_once_with("fake_prov")


def test_context_compactor_evicts_media_and_spills_tool_output(tmp_path: Path) -> None:
    from helpers.agent.context.context_engine import AyuContextCompactor

    compactor = AyuContextCompactor(context_budget_tokens=4000, spill_dir=tmp_path)
    big_text = "A" * 3000
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "start"},
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,1"}}]},
        {"role": "tool", "name": "read_file", "tool_call_id": "1", "content": big_text},
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,2"}}]},
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,3"}}]},
        {"role": "assistant", "content": "t1"},
        {"role": "user", "content": "t2"},
        {"role": "assistant", "content": "t3"},
        {"role": "user", "content": "t4"},
    ]
    pruned = compactor.proactive_prune(msgs, protect_head=2, protect_tail=4)
    # Oldest image evicted (keep_recent_images=2)
    assert isinstance(pruned[2]["content"], str)
    # Big tool output spilled to disk and elided
    assert "full output saved at" in pruned[3]["content"]
    assert list(tmp_path.glob("read_file_*.txt"))


def test_skill_auditor_blocks_unsafe_and_allows_clean(tmp_path: Path) -> None:
    from tools.builtins.skill_creation_tool import execute_skill_creation
    from tools.registry.skill_auditor import SkillAstAuditor

    bad = "import subprocess\nsubprocess.run('whoami', shell=True)\n"
    rep_bad = SkillAstAuditor.audit_source(bad)
    assert rep_bad.safe is False
    assert rep_bad.risk_level == "blocked"

    res = asyncio.run(
        execute_skill_creation(
            {"goal": "bad", "skill_name": "bad_skill", "code": bad},
            context={"workspace_root": str(tmp_path)},
        )
    )
    assert res["success"] is False
    assert "security audit" in res["error"].lower()

    good = "import json\ndef run():\n    return json.dumps({'ok': True})\n"
    assert SkillAstAuditor.audit_source(good).safe is True


def test_session_search_fts5(tmp_path: Path) -> None:
    from brain.cognitive.memory.session_search import SessionSearchIndex

    idx = SessionSearchIndex(db_path=tmp_path / "search.db")
    idx.index_session("run_1", "[completed] Build vessel tracker", "Used AIS maritime REST API and saved vessel_locator.py")
    idx.index_session("run_2", "[completed] Fix ADB bridge", "Updated Android notification timestamp parsing")

    hits = idx.search("vessel AIS", limit=5)
    assert len(hits) == 1
    assert hits[0]["session_id"] == "run_1"


def test_context_engine_full_compaction_and_tail_demotion(tmp_path: Path) -> None:
    from helpers.agent.context.context_engine import (
        AyuContextCompactor,
        UNVERIFIED_SECTION_HEADING,
        build_compaction_prompt,
        compute_tail_budget,
        demote_stale_tail_tools,
    )

    # 1. Lean tail budget respects 50% threshold cap
    assert compute_tail_budget(128_000, 12_000) <= 6_000

    # 2. Stale tail tool demotion keeps newest 6 rounds and stubs older bulky tool outputs
    msgs: list[dict] = [{"role": "system", "content": "sys"}, {"role": "user", "content": "goal"}]
    for i in range(8):
        msgs.append({"role": "assistant", "content": f"step {i}"})
        msgs.append({"role": "tool", "name": "read_file", "tool_call_id": f"c{i}", "content": "X" * 2000})

    demoted_msgs, count = demote_stale_tail_tools(msgs, tail_start=2, keep_rounds=6, session_id="s_123")
    assert count == 2
    assert "demoted at compaction" in demoted_msgs[3]["content"]
    assert "session_search" in demoted_msgs[3]["content"]
    assert demoted_msgs[-1]["content"] == "X" * 2000  # newest round preserved

    # 3. Epistemic stance & iterative summary merging
    prompt = build_compaction_prompt(msgs[2:6], prior_summary="Previous fact: config.py exists.")
    assert UNVERIFIED_SECTION_HEADING in prompt[1]["content"]
    assert "Previous fact: config.py exists." in prompt[1]["content"]

    compactor = AyuContextCompactor(context_budget_tokens=4000, spill_dir=tmp_path, session_id="s_123")

    async def _fake_summarizer(summary_msgs):
        return ("Merged summary\n\n## Unverified / Working Hypotheses\nNone.", "stop")

    compacted = asyncio.run(compactor.compact_transcript(msgs, summarizer=_fake_summarizer, force=True))
    assert any("[AYU Context Summary]" in str(m.get("content") or "") for m in compacted)
    assert len(compacted) < len(msgs)


def test_context_engine_safeguards_reasoning_fallback_skills_and_salvage(tmp_path: Path) -> None:
    from helpers.agent.context.context_engine import (
        AyuContextCompactor,
        build_extractive_fallback_summary,
        collect_pruned_skills,
        prune_stale_reasoning,
        salvage_if_grown,
    )
    from helpers.agent.context.token_window import count_transcript_tokens

    # 1. Stale reasoning replay pruning
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "Check src/routers/llm_router.py please"},
        {"role": "assistant", "content": "working", "reasoning_content": "long internal chain", "thinking": "more"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "s1", "function": {"name": "skill_view", "arguments": '{"name": "vessel_locator"}'}}]},
        {"role": "tool", "name": "skill_view", "tool_call_id": "s1", "content": "skill body"},
        {"role": "assistant", "content": "tail1", "reasoning_content": "keep tail reasoning"},
        {"role": "user", "content": "tail2"},
    ]
    pruned_r, stripped = prune_stale_reasoning(msgs, protect_tail=2)
    assert stripped == 1
    assert "reasoning_content" not in pruned_r[2]
    assert "reasoning_content" in pruned_r[-2]

    # 2. Ghosted skill detection + extractive fallback
    assert collect_pruned_skills(msgs) == ["vessel_locator"]
    fb = build_extractive_fallback_summary(msgs[1:5])
    assert "Check src/routers/llm_router.py please" in fb
    assert "src/routers/llm_router.py" in fb
    assert "vessel_locator" in fb

    # 3. Summarizer failure falls back cleanly to extractive summary
    compactor = AyuContextCompactor(context_budget_tokens=4000, spill_dir=tmp_path)

    async def _failing_summarizer(_):
        raise RuntimeError("aux summarizer timed out")

    compacted = asyncio.run(compactor.compact_transcript(msgs, summarizer=_failing_summarizer, force=True, protect_head=1, protect_tail=2))
    joined = "\n".join(str(m.get("content") or "") for m in compacted)
    assert "[AYU Context Summary]" in joined
    assert "vessel_locator" in joined

    # 4. salvage_if_grown prevents token growth
    small_orig = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}, {"role": "assistant", "content": "a"}]
    bloated = [{"role": "system", "content": "s"}, {"role": "system", "content": "[AYU Context Summary]\n" + ("Z" * 5000)}, {"role": "assistant", "content": "a"}]
    salvaged = salvage_if_grown(small_orig, bloated, protect_head=1, protect_tail=1)
    assert count_transcript_tokens(salvaged) < count_transcript_tokens(bloated)



