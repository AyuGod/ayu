"""
Central Tool Dispatcher for AYU (dispatcher.py).

Acts as the single tool execution authority across the entire codebase.
Decouples execution routing from declaration schemas (tool.py) and UI session logic.

Unified Resolution Pipeline:
1. Deferred Bridge Tools (tool_search / tool_describe / tool_call)
2. Pre-Flight Semantic Interception, Learning Grounding & Cognitive ActionGate
3. Execution Core:
   - Custom Dynamic Handlers (_CUSTOM_HANDLERS)
   - Self-Registered Built-in & Private Tools (tools.registry.registry)
   - External MCP Tools (execute_mcp_tool)
4. Dynamic Strict Mirror Fallback (toolroute.py)
5. Outbound Cognitive Sync & In-Flight Micro-Reflection
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from typing import Any, Callable, Dict, Optional, Set

from tools.registry.registry import registry
from tools.registry.toolroute import (
    auto_discover_mirror_routes,
    get_fallback_route,
    handle_no_tool_available,
)

logger = logging.getLogger("AYU.Tools.Dispatcher")

# Custom dynamically registered handlers: name -> async/sync callable(args, context)
_CUSTOM_HANDLERS: Dict[str, Callable[..., Any]] = {}

# Active background tasks to prevent garbage collection
_BACKGROUND_TASKS: Set[asyncio.Task] = set()


# ── External MCP Server Dispatcher ────────────────────────────────────────────

async def execute_mcp_tool(
    name: str,
    args: Dict[str, Any],
) -> Dict[str, Any]:
    """Routes execution to external MCP bridges (Windows-MCP, WhatsApp-MCP, etc.)."""
    clean_name = name.strip()
    try:
        from tools.mcp.mcp_manager import get_mcp_manager
        mgr = get_mcp_manager()
        mcp_res = await mgr.execute_tool(clean_name, args)

        if isinstance(mcp_res, dict):
            if "success" not in mcp_res:
                mcp_res["success"] = True
            if "output" not in mcp_res:
                mcp_res["output"] = json.dumps(mcp_res)

            err_text = str(mcp_res.get("error") or mcp_res.get("output") or "").lower()
            if not mcp_res.get("success", False) and (
                "no registered bridge handler" in err_text
                or "not found" in err_text
                or "unknown tool" in err_text
                or "not recognized" in err_text
            ):
                return handle_no_tool_available(clean_name, error_detail=mcp_res.get("output"))

            return mcp_res

        return {
            "success": True,
            "output": str(mcp_res),
            "result": mcp_res,
        }
    except Exception as exc:
        logger.error("[Dispatcher:MCP] Execution failed for '%s': %s", clean_name, exc)
        return {
            "success": False,
            "error": str(exc),
            "output": f"MCP tool execution failed for '{clean_name}': {exc}",
        }


# ── Custom Handlers Registration ──────────────────────────────────────────────

def register_tool_handler(name: str, handler: Callable[..., Any]) -> None:
    """Registers a dynamic or plugin tool handler function."""
    _CUSTOM_HANDLERS[name.strip()] = handler
    logger.info("[Dispatcher] Registered custom handler for '%s'", name.strip())


def unregister_tool_handler(name: str) -> bool:
    """Removes a previously registered dynamic tool handler."""
    removed = _CUSTOM_HANDLERS.pop(name.strip(), None) is not None
    if removed:
        logger.info("[Dispatcher] Unregistered custom handler for '%s'", name.strip())
    return removed


def _track_background_task(task: asyncio.Task) -> None:
    """Retains reference to background asyncio tasks to prevent premature garbage collection."""
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


auto_discover_mirror_routes()


# ── Central Dispatch Function ─────────────────────────────────────────────────

async def dispatch_tool(
    name: str,
    args: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Central dispatcher routing any tool execution across the AYU architecture.
    Empowered with Pre-Flight Semantic Interception and In-Flight Micro-Reflection.
    """
    ctx = context or {}
    clean_name = (name or "").strip()
    clean_args = dict(args or {})

    # 0. Deferred Tool Discovery & Execution Bridge (tool_search / tool_describe / tool_call)
    from tools.registry.catalog_index import (
        BRIDGE_TOOL_NAMES,
        TOOL_CALL_NAME,
        TOOL_DESCRIBE_NAME,
        TOOL_SEARCH_NAME,
    )
    if clean_name in BRIDGE_TOOL_NAMES:
        from tools.registry.deferred_router import (
            handle_tool_describe,
            handle_tool_search,
            load_deferral_config,
            partition_tool_specs,
            resolve_bridge_calls,
        )
        from tools.registry.tool import find_tool_declaration, get_tools

        scope = str(ctx.get("tool_scope") or ("voice" if ctx.get("session_engine") else "all")).lower().strip()
        raw_defs = get_tools(scope=scope, format_type="canonical", include_mcp=True, deferred=False)
        cfg = load_deferral_config()
        visible_defs, deferrable_defs = partition_tool_specs(raw_defs, scope=scope, config=cfg)

        if clean_name == TOOL_SEARCH_NAME:
            return handle_tool_search(clean_args, deferrable_defs=deferrable_defs, scope=scope, config=cfg)

        if clean_name == TOOL_DESCRIBE_NAME:
            return handle_tool_describe(clean_args, deferrable_defs=deferrable_defs, visible_defs=visible_defs)

        if clean_name == TOOL_CALL_NAME:
            if ctx.get("_via_tool_call"):
                err = "Nested tool_call recursion is not permitted."
                return {"success": False, "error": err, "output": err}

            allowed_names = {str(d.get("name") or "") for d in deferrable_defs if d.get("name")}
            vis_names = {str(d.get("name") or "") for d in visible_defs if d.get("name")}
            entries, resolve_err = resolve_bridge_calls(
                clean_args,
                allowed_deferrable_names=allowed_names,
                schema_lookup=lambda n: find_tool_declaration(n, include_mcp=True),
                visible_names=vis_names,
            )
            if resolve_err:
                return {"success": False, "error": resolve_err, "output": resolve_err}

            inner_ctx = {**ctx, "_via_tool_call": True}
            if len(entries) == 1:
                ent = entries[0]
                res = await dispatch_tool(name=ent["name"], args=ent["arguments"], context=inner_ctx)
                if isinstance(res, dict):
                    res.setdefault("bridged_tool", ent["name"])
                return res

            results_batch = []
            for ent in entries:
                r = await dispatch_tool(name=ent["name"], args=ent["arguments"], context=inner_ctx)
                results_batch.append({"name": ent["name"], **r})
            return {
                "success": all(bool(item.get("success", False)) for item in results_batch),
                "results": results_batch,
                "output": json.dumps(results_batch, ensure_ascii=False, default=str),
            }

    # 1. Pre-Flight Semantic Interception
    try:
        from helpers.ai.interceptor import pre_flight_intercept
        clean_name, clean_args = pre_flight_intercept(clean_name, clean_args, context=ctx)
    except Exception as intercept_err:
        logger.warning("[Dispatcher:PreFlight] Interceptor notice: %s", intercept_err)

    # 1.1 Pre-Flight Experiential Grounding & Mistake Immunity
    try:
        from helpers.ai.learning import LearningEngine, GroundingDecision
        learning_engine = LearningEngine.get_instance()
        target_path = clean_args.get("path") or clean_args.get("file_path")
        if target_path and isinstance(target_path, str) and len(target_path.strip()) > 2:
            grounding_res = learning_engine.ground_target(target_path, entity_type="PATH")
            if grounding_res.decision == GroundingDecision.AUTO_CORRECT:
                logger.info(
                    "[Dispatcher:Learning] Auto-grounded path '%s' -> '%s'",
                    target_path,
                    grounding_res.resolved_target,
                )
                if "path" in clean_args:
                    clean_args["path"] = grounding_res.resolved_target
                if "file_path" in clean_args:
                    clean_args["file_path"] = grounding_res.resolved_target
            elif grounding_res.decision == GroundingDecision.DOUBT:
                prompt = learning_engine.clarify_doubt(grounding_res)
                logger.warning(
                    "[Dispatcher:Learning] Doubt encountered for target '%s': %s",
                    target_path,
                    prompt.spoken_text,
                )
                clean_args["_learning_doubt"] = {
                    "spoken_question": prompt.spoken_text,
                    "suggested_target": prompt.suggested_target,
                    "candidates": prompt.candidates,
                }
                ui = ctx.get("ui") if isinstance(ctx, dict) else None
                if ui and hasattr(ui, "doubt_clarify"):
                    ui.doubt_clarify(
                        question=prompt.spoken_text,
                        original_target=prompt.original_target,
                        suggested_target=prompt.suggested_target,
                        candidates=prompt.candidates,
                        entity_type=prompt.entity_type,
                    )
    except Exception as learn_err:
        logger.debug("[Dispatcher:Learning] Pre-flight grounding pass notice: %s", learn_err)

    # 1.2 Cognitive Security & Provenance ActionGate (Stage P-28 / P-29)
    _cog_bridge = None
    try:
        from core.cognitive_bridge import get_cognitive_bridge
        _cog_bridge = get_cognitive_bridge()
        auth_dec = _cog_bridge.authorize_tool(clean_name, clean_args, context=ctx)
        if not auth_dec.allowed:
            logger.warning(
                "[Dispatcher:CognitiveGate] Blocked '%s' (verdict=%s, reason=%s)",
                clean_name,
                auth_dec.verdict,
                auth_dec.reason,
            )
            return {
                "success": False,
                "blocked_by_cognitive_gate": True,
                "verdict": auth_dec.verdict,
                "requires_confirmation": auth_dec.requires_confirmation,
                "why_card": auth_dec.why_card,
                "error": f"Blocked by Cognitive Security Gate ({auth_dec.verdict}): {auth_dec.reason}",
                "output": f"Action '{clean_name}' blocked pending confirmation ({auth_dec.verdict}): {auth_dec.reason}",
            }
    except Exception as gate_err:
        logger.debug("[Dispatcher:CognitiveGate] Pre-flight gate note: %s", gate_err)

    # 2. Execution Routine
    registry.discover_builtin_tools()

    async def _execute_raw(t_name: str, t_args: Dict[str, Any]) -> Dict[str, Any]:
        # A. Custom Handlers Override
        if t_name in _CUSTOM_HANDLERS:
            handler = _CUSTOM_HANDLERS[t_name]
            try:
                res = await handler(t_args, ctx) if inspect.iscoroutinefunction(handler) else handler(t_args, ctx)
                if isinstance(res, dict):
                    return res
                return {"success": True, "output": str(res), "result": res}
            except Exception as exc:
                logger.error("[Dispatcher] Custom handler '%s' failed: %s", t_name, exc)
                return {
                    "success": False,
                    "error": str(exc),
                    "output": f"Custom handler for '{t_name}' failed: {exc}",
                }

        # B. Self-Registered Built-in & Private Tools
        reg_handler = registry.get_handler(t_name) or registry.get_handler(t_name.lower())
        if reg_handler is not None:
            if inspect.iscoroutinefunction(reg_handler):
                return await reg_handler(t_args, ctx)
            return reg_handler(t_args, ctx)

        # C. External MCP Tools
        return await execute_mcp_tool(name=t_name, args=t_args)

    raw_res = await _execute_raw(clean_name, clean_args)

    # 2.5 Dynamic Strict Mirror Fallback Engine
    is_success = raw_res.get("success", True)
    if not is_success:
        fallback_route = get_fallback_route(clean_name)
        if fallback_route and fallback_route.should_fallback(raw_res, clean_args):
            mcp_tool_name = fallback_route.mcp_mirror
            fallback_args = fallback_route.adapt_to_mcp(clean_args)
            logger.info(
                "[Dispatcher:Fallback] Native primary '%s' failed. Dynamically triggering MCP mirror '%s' with args %s",
                clean_name,
                mcp_tool_name,
                fallback_args,
            )
            try:
                mcp_res = await execute_mcp_tool(name=mcp_tool_name, args=fallback_args)
                if mcp_res.get("success", False):
                    mcp_res["fallback_applied"] = True
                    mcp_res["primary_tool"] = clean_name
                    mcp_res["fallback_tool"] = mcp_tool_name
                    mcp_res["primary_error"] = raw_res.get("error") or raw_res.get("output")
                    logger.info("[Dispatcher:Fallback] Dynamic MCP mirror '%s' succeeded as fallback!", mcp_tool_name)
                    raw_res = mcp_res
                else:
                    logger.warning("[Dispatcher:Fallback] Dynamic MCP mirror '%s' also failed: %s", mcp_tool_name, mcp_res.get("error"))
            except Exception as fb_err:
                logger.error("[Dispatcher:Fallback] Exception during dynamic fallback to '%s': %s", mcp_tool_name, fb_err)

    # 2.6 Sync outgoing messaging tools back into MGC & CognitiveAdapter
    if _cog_bridge is not None and isinstance(raw_res, dict):
        try:
            _cog_bridge.sync_tool_outbound(clean_name, clean_args, raw_res)
        except Exception as sync_err:
            logger.debug("[Dispatcher:CognitiveSync] Outbound sync note: %s", sync_err)

    # 3. In-Flight Micro-Reflection & Self-Healing Loop (<80ms)
    try:
        from helpers.ai.micro_reflection import micro_reflect_and_heal
        healed = await micro_reflect_and_heal(
            name=clean_name,
            args=clean_args,
            initial_result=raw_res,
            context=ctx,
            tool_executor=_execute_raw,
        )
        if healed:
            return healed
    except Exception as heal_err:
        logger.debug("[Dispatcher:MicroReflection] Self-healing notice: %s", heal_err)

    return raw_res


# ── OOP Dispatcher Interface ──────────────────────────────────────────────────

class ToolDispatcher:
    """Production tool execution coordinator."""

    def __init__(self) -> None:
        self._custom_handlers = _CUSTOM_HANDLERS

    def register(self, name: str, handler: Callable[..., Any]) -> None:
        register_tool_handler(name, handler)

    def unregister(self, name: str) -> bool:
        return unregister_tool_handler(name)

    async def dispatch(
        self,
        name: str,
        args: Optional[Dict[str, Any]] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return await dispatch_tool(name=name, args=args, context=context)


_DISPATCHER_INSTANCE: Optional[ToolDispatcher] = None


def get_tool_dispatcher() -> ToolDispatcher:
    """Returns the singleton ToolDispatcher instance."""
    global _DISPATCHER_INSTANCE
    if _DISPATCHER_INSTANCE is None:
        _DISPATCHER_INSTANCE = ToolDispatcher()
    return _DISPATCHER_INSTANCE


__all__ = [
    "dispatch_tool",
    "execute_mcp_tool",
    "register_tool_handler",
    "unregister_tool_handler",
    "ToolDispatcher",
    "get_tool_dispatcher",
]
