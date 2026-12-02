"""
Command Execution & Dispatching Routes for DRONZER Server.
Handles command catalog listing, single/batch execution over WebSocket,
and external HTTP forwarder configuration.
"""

import uuid
import asyncio
import logging
from typing import Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query, BackgroundTasks

from src.registry.registry import COMMAND_REGISTRY
from src.vault import db
from src.vault.storage import storage_manager
from src.core.forwarder import http_forwarder
from src.core.websocket_manager import ws_manager
from src.core.models import (
    TargetServerConfig,
    CommandOutputPayload,
    DispatchReceipt,
    ExecuteCommandRequest,
    DispatchAllRequest,
)

logger = logging.getLogger("dronzer_commands")
router = APIRouter()

# Bounded concurrency semaphore for broadcast and fan-out dispatches across up to 100+ connected clients
COMMAND_FANOUT_SEMAPHORE = asyncio.Semaphore(20)


async def dispatch_single_command_flow(
    command_name: str,
    arg: Optional[str] = None,
    device_id: Optional[str] = None,
    custom_target_url: Optional[str] = None,
    timeout: float = 12.0,
) -> DispatchReceipt:
    """
    Executes a DRONZER command directly on a live Android device over WebSocket,
    stores returned outputs and media in SQLite & filesystem, and forwards an HTTP POST request to the destination.
    """
    cmd_name = command_name.lower().strip().removeprefix("!")
    cmd_def = COMMAND_REGISTRY.get(cmd_name)
    if not cmd_def:
        raise HTTPException(status_code=400, detail=f"Unknown DRONZER command: '!{command_name}'")

    effective_arg = arg if arg is not None else cmd_def.default_arg

    # Verify active connected devices
    active_devices = list(ws_manager.device_connections.keys())
    if not active_devices:
        raise HTTPException(
            status_code=503,
            detail="No DRONZER devices are currently connected via WebSocket. Connect the Android app to ws://<server>:<port>/ws/device/{device_id}.",
        )

    if device_id:
        if device_id not in ws_manager.device_connections:
            raise HTTPException(
                status_code=404,
                detail=f"Target device '{device_id}' is offline. Active WebSocket connection required.",
            )
        effective_device = device_id
    else:
        effective_device = active_devices[0]

    # Execute on real device over WebSocket
    dispatch_id = str(uuid.uuid4())
    full_cmd_str = f"!{cmd_name} {effective_arg}".strip() if effective_arg else f"!{cmd_name}"
    logger.info(f"Executing {full_cmd_str:<16} │ Device: {effective_device} │ ID: {dispatch_id[:8]}")

    live_result = await ws_manager.execute_and_await_output(
        effective_device, full_cmd_str, timeout=timeout, dispatch_id=dispatch_id
    )
    if live_result is None:
        raise HTTPException(
            status_code=504,
            detail=f"Device '{effective_device}' did not return command output within {timeout}s timeout.",
        )

    if isinstance(live_result, dict) and "output" in live_result:
        output_data = live_result["output"]
        target_fn = live_result.get("file_name")
    else:
        output_data = live_result
        target_fn = None

    device_meta = ws_manager.device_metadata.get(effective_device, {})
    device_model = device_meta.get("model", "Android Device")

    # Store media/text on filesystem (archive older versions) and persist in SQLite
    rel_media_path, summary_text, file_size = storage_manager.save_payload_media(
        device_id=effective_device,
        command=cmd_name,
        output_type=cmd_def.output_type.value,
        output_content=output_data,
        file_name=target_fn,
    )

    db.log_command_output(
        dispatch_id=dispatch_id,
        device_id=effective_device,
        command=cmd_name,
        category=cmd_def.category.value,
        status="success",
        output_type=cmd_def.output_type.value,
        output_text=str(output_data) if cmd_def.output_type.value == "text" else summary_text,
        media_path=rel_media_path,
        file_name=target_fn,
        file_size_bytes=file_size,
    )

    # Construct payload and send HTTP POST forward
    payload = CommandOutputPayload(
        dispatch_id=dispatch_id,
        device_id=effective_device,
        device_model=device_model,
        command=cmd_name,
        category=cmd_def.category.value,
        status="success",
        output_type=cmd_def.output_type.value,
        output=output_data,
        file_name=target_fn,
        metadata={
            "source": "live_websocket",
            "argument": effective_arg,
            "syntax": cmd_def.syntax,
            "media_path": rel_media_path,
            "file_size": file_size,
        },
    )

    receipt = await http_forwarder.send_output_to_server(payload, custom_url=custom_target_url)

    # Attach live new output details directly to receipt
    receipt.output = output_data
    receipt.output_text = str(output_data) if cmd_def.output_type.value == "text" else summary_text
    receipt.media_path = rel_media_path
    receipt.device_id = effective_device
    receipt.summary = summary_text

    # Record receipt in SQLite
    db.record_http_receipt(receipt.model_dump())

    # Broadcast event to operators with new output
    await ws_manager.broadcast_to_operators({
        "event": "command_dispatched",
        "command": cmd_name,
        "device_id": effective_device,
        "receipt": receipt.model_dump(),
        "payload": payload.model_dump(),
        "output": output_data,
        "output_text": receipt.output_text,
        "media_path": rel_media_path,
    })

    return receipt


@router.get("/api/commands", tags=["Commands"])
async def list_all_commands():
    """Returns the complete registry of all 48 DRONZER commands with metadata."""
    grouped: Dict[str, list] = {}
    for cmd in COMMAND_REGISTRY.values():
        cat = cmd.category.value
        if cat not in grouped:
            grouped[cat] = []
        grouped[cat].append(cmd.model_dump())
    return {
        "total_commands": len(COMMAND_REGISTRY),
        "categories": list(grouped.keys()),
        "commands_by_category": grouped,
        "all_commands": [c.model_dump() for c in COMMAND_REGISTRY.values()],
    }


@router.post("/api/commands/execute", tags=["Commands"])
async def execute_command(req: ExecuteCommandRequest):
    """
    Executes a DRONZER command directly on live devices over WebSocket and forwards via HTTP.
    Supports targeting a specific device_id, the first active device, or 'all' connected units.
    """
    if req.device_id and req.device_id.lower() == "all":
        active_devs = list(ws_manager.device_connections.keys())
        if not active_devs:
            raise HTTPException(
                status_code=503,
                detail="No DRONZER devices are currently connected via WebSocket.",
            )
        async def _bounded_dispatch(dev_id: str):
            async with COMMAND_FANOUT_SEMAPHORE:
                return await dispatch_single_command_flow(
                    command_name=req.command,
                    arg=req.arg,
                    device_id=dev_id,
                    custom_target_url=req.target_server_url,
                    timeout=req.timeout,
                )

        tasks = [_bounded_dispatch(dev_id) for dev_id in active_devs]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        receipts = [r for r in results if isinstance(r, DispatchReceipt)]
        return {
            "message": f"Broadcast command '!{req.command}' to {len(active_devs)} connected devices.",
            "total_targeted": len(active_devs),
            "successful_count": len(receipts),
            "receipts": receipts,
        }
    else:
        receipt = await dispatch_single_command_flow(
            command_name=req.command,
            arg=req.arg,
            device_id=req.device_id,
            custom_target_url=req.target_server_url,
            timeout=req.timeout,
        )
        return {
            "message": f"Command '!{req.command}' executed on live device '{receipt.target_url}', persisted, and forwarded via HTTP.",
            "receipt": receipt,
            "output": receipt.output,
            "output_text": receipt.output_text,
            "media_path": receipt.media_path,
            "device_id": receipt.device_id or req.device_id,
            "command": req.command,
        }


@router.post("/api/commands/dispatch-all", tags=["Commands"])
async def dispatch_all_commands(req: DispatchAllRequest, background_tasks: BackgroundTasks):
    """
    Iterates through ALL available DRONZER commands on the live connected device,
    stores responses in SQLite/filesystem, and sends an HTTP request to the target server for each!
    """
    if not ws_manager.device_connections:
        raise HTTPException(
            status_code=503,
            detail="No DRONZER devices are currently connected via WebSocket. Connect a real device first.",
        )

    target_url = req.target_server_url or http_forwarder.config.target_url
    results: List[DispatchReceipt] = []

    logger.info(f"Starting batch dispatch of ALL DRONZER commands to live device: {target_url}")

    for cmd_name, cmd_def in COMMAND_REGISTRY.items():
        if cmd_def.is_destructive and not req.include_destructive:
            logger.info(f"Skipping destructive command '!{cmd_name}'")
            continue

        try:
            receipt = await dispatch_single_command_flow(
                command_name=cmd_name,
                arg=cmd_def.default_arg,
                device_id=req.device_id,
                custom_target_url=target_url,
                timeout=req.timeout_per_command,
            )
            results.append(receipt)
        except Exception as e:
            logger.warning(f"Batch execution error for '!{cmd_name}': {e}")

        if req.delay_between_commands_seconds > 0:
            await asyncio.sleep(req.delay_between_commands_seconds)

    success_count = sum(1 for r in results if r.success)
    fail_count = len(results) - success_count

    return {
        "status": "completed",
        "target_url": target_url,
        "total_commands_dispatched": len(results),
        "success_count": success_count,
        "failure_count": fail_count,
        "receipts": results,
    }


@router.post("/api/output/forward", tags=["Forwarding"])
async def forward_custom_output(payload: CommandOutputPayload, custom_url: Optional[str] = None):
    """Directly forwards an externally generated DRONZER command output to the target server."""
    receipt = await http_forwarder.send_output_to_server(payload, custom_url=custom_url)
    db.record_http_receipt(receipt.model_dump())
    return {"message": "Output forwarded to target server", "receipt": receipt}


@router.get("/api/config/target-server", tags=["Configuration"])
async def get_target_server_config():
    """Retrieve current target server configuration."""
    return http_forwarder.config.model_dump()


@router.post("/api/config/target-server", tags=["Configuration"])
async def update_target_server_config(config: TargetServerConfig):
    """Dynamically update target destination URL, auth header, or retry settings."""
    http_forwarder.update_config(config)
    return {"message": "Target server configuration updated successfully", "config": config}


@router.get("/api/history", tags=["Forwarding"])
async def get_dispatch_history(limit: int = Query(50, ge=1, le=200)):
    """Returns recent command output HTTP dispatch history and receipts from SQLite."""
    db_history = db.get_recent_http_history(limit=limit)
    return {"total_in_history": len(db_history), "history": db_history}

