"""
connections/instagram/mcp/server.py
═══════════════════════════════════════════════════════════════════════════════
Standalone JSON-RPC 2.0 stdio Model Context Protocol (MCP) server.
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, Dict

from ..service import InstagramService
from .schemas import MCP_TOOLS


def run_mcp_stdio() -> None:
    """Standard JSON-RPC stdio handler for running as a standalone MCP server."""
    svc = InstagramService.instance()
    sys.stderr.write("Instagram MCP Server listening on stdio...\n")
    sys.stderr.flush()

    while True:
        line = sys.stdin.readline()
        if not line:
            if os.environ.get("AYU_DAEMON") == "1":
                time.sleep(1)
                continue
            break
        req: Dict[str, Any] = {}
        try:
            req = json.loads(line)
            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params", {})

            if method == "initialize":
                resp: Dict[str, Any] = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "instagram-mcp", "version": "1.0.0"},
                    },
                }
            elif method == "notifications/initialized":
                continue
            elif method == "tools/list":
                resp: Dict[str, Any] = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": MCP_TOOLS},
                }
            elif method == "tools/call":
                name = params.get("name")
                args = params.get("arguments", {})

                if name == "instagram_get_inbox":
                    res: Any = svc.get_inbox(amount=args.get("limit", 5))
                elif name == "instagram_send_dm":
                    res = svc.send_dm(
                        args["recipient"],
                        args["message"],
                        open_in_browser=args.get("open_in_browser", True),
                    )
                elif name == "instagram_post_photo":
                    res = svc.post_photo(
                        args["image_path"],
                        caption=args.get("caption", ""),
                        open_in_browser=args.get("open_in_browser", True),
                    )
                elif name == "instagram_post_reel":
                    res = svc.post_reel(
                        args["video_path"],
                        caption=args.get("caption", ""),
                        thumbnail_path=args.get("thumbnail_path"),
                        open_in_browser=args.get("open_in_browser", True),
                    )
                elif name == "instagram_get_user_info":
                    res = svc.get_user_profile(args["username"])
                else:
                    raise ValueError(f"Unknown tool: {name}")

                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": json.dumps(res, indent=2)}
                        ]
                    },
                }
            else:
                resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}

            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        except Exception as exc:
            err_resp = {
                "jsonrpc": "2.0",
                "id": req.get("id"),
                "error": {"code": -32603, "message": str(exc)},
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()
