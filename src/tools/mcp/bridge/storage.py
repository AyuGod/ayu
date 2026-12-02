"""
src/tools/mcp/bridge/storage.py
═══════════════════════════════════════════════════════════════════════════════
Persistent Storage & Logging Engine for MCP Tools & Media Assets.

Captures and stores all MCP tool interactions into .config/.mcp:
1. Daily Structured Logs:
   - Streaming JSONL: .config/.mcp/logs/YYYY-MM-DD/tool_calls.jsonl
   - Detailed Full Payload: .config/.mcp/logs/YYYY-MM-DD/<call_id>_<tool>.json
2. Media & Image Asset Storage:
   - Binary Images: .config/.mcp/images/YYYY-MM-DD/<call_id>_<filename>.[jpg|png|webp]
   - Companion Metadata: .config/.mcp/images/YYYY-MM-DD/<call_id>_<filename>.meta.json
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    from PIL import Image as PILImage
    import io as _io
    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False

try:
    import httpx
    _HAS_HTTPX = True
except ImportError:
    _HAS_HTTPX = False

from core.config import (
    MCP_STORAGE_DIR as DEFAULT_MCP_STORAGE_DIR,
    PROJECT_ROOT as _PROJECT_ROOT,
)

logger = logging.getLogger("AYU.MCPStorage")

_IMAGE_URL_PATTERN = re.compile(
    r'https?://[^\s"\'<>]+\.(?:jpg|jpeg|png|webp|gif|bmp|tiff)(?:\?[^\s"\'<>]*)?',
    re.IGNORECASE,
)

_IMAGE_KEYS = {"url", "hdurl", "image", "img_src", "image_url", "media_url", "href"}


class MCPStorage:
    """Manages persistent logging of tool calls and downloading/storing image assets."""

    _instance: Optional[MCPStorage] = None

    def __init__(self, base_dir: Optional[Path] = None):
        self.base_dir = Path(base_dir) if base_dir else DEFAULT_MCP_STORAGE_DIR
        self.logs_dir = self.base_dir / "logs"
        self.images_dir = self.base_dir / "images"
        self.data_dir = self.base_dir / "data"

        # Ensure base directories exist
        for d in (self.base_dir, self.logs_dir, self.images_dir, self.data_dir):
            try:
                d.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                logger.debug("Storage directory creation notice for %s: %s", d, e)

    @classmethod
    def get_instance(cls, base_dir: Optional[Path] = None) -> MCPStorage:
        """Singleton accessor."""
        if cls._instance is None:
            cls._instance = cls(base_dir)
        return cls._instance

    def _get_date_str(self) -> str:
        return datetime.now().strftime("%Y-%m-%d")

    def _get_call_id(self, tool_name: str) -> str:
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_tool = re.sub(r"[^a-zA-Z0-9_]", "_", tool_name)[:24].strip("_")
        unique_suffix = os.urandom(3).hex()
        return f"{timestamp_str}_{safe_tool}_{unique_suffix}"

    def _get_image_dimensions(self, image_bytes: bytes) -> Tuple[Optional[int], Optional[int], Optional[str]]:
        """Extracts width, height, and format if PIL is available."""
        if not _HAS_PIL:
            return None, None, None
        try:
            with PILImage.open(_io.BytesIO(image_bytes)) as img:
                return img.width, img.height, img.format
        except Exception:
            return None, None, None

    def _extract_image_urls(self, structured_data: Any, output_texts: List[str]) -> List[str]:
        """Extracts all HTTP image URLs from structured JSON or raw text output."""
        urls: List[str] = []
        seen = set()

        def add_url(u: str) -> None:
            if not isinstance(u, str):
                return
            cleaned = u.strip()
            if cleaned.startswith("http") and cleaned not in seen:
                # Filter for common image extensions or known image domains
                parsed = urllib.parse.urlparse(cleaned)
                path_lower = parsed.path.lower()
                if any(path_lower.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")):
                    seen.add(cleaned)
                    urls.append(cleaned)

        # 1. Inspect structured JSON dicts/lists
        def walk_structured(node: Any) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    if k.lower() in _IMAGE_KEYS and isinstance(v, str):
                        add_url(v)
                    else:
                        walk_structured(v)
            elif isinstance(node, list):
                for item in node:
                    walk_structured(item)

        if structured_data is not None:
            walk_structured(structured_data)

        # 2. Inspect raw text strings via regex
        for text in output_texts:
            if isinstance(text, str):
                for match in _IMAGE_URL_PATTERN.findall(text):
                    add_url(match)

        return urls

    async def _download_image_url(self, url: str, timeout_seconds: float = 12.0) -> Optional[bytes]:
        """Downloads an image binary from a public URL."""
        if _HAS_HTTPX:
            try:
                async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=True) as client:
                    resp = await client.get(url, headers={"User-Agent": "AYU-AI-Companion/1.0 (Windows)"})
                    if resp.status_code == 200 and resp.content:
                        return resp.content
            except Exception as e:
                logger.warning("[MCPStorage] Failed to download image from %s: %s", url, e)
        else:
            # Synchronous urllib fallback in executor
            loop = asyncio.get_running_loop()
            def fetch():
                import urllib.request
                req = urllib.request.Request(url, headers={"User-Agent": "AYU-AI-Companion/1.0 (Windows)"})
                with urllib.request.urlopen(req, timeout=timeout_seconds) as r:
                    return r.read()
            try:
                return await loop.run_in_executor(None, fetch)
            except Exception as e:
                logger.warning("[MCPStorage] Urllib fallback failed for %s: %s", url, e)
        return None

    async def record_tool_call(
        self,
        server: str,
        tool: str,
        arguments: Dict[str, Any],
        content_items: List[Any],
        output_texts: List[str],
        structured_data: Any,
        is_error: bool,
        duration_ms: float,
    ) -> List[Dict[str, Any]]:
        """
        Processes and stores tool execution logs and extracted images with metadata.
        Returns a list of saved image descriptors.
        """
        date_str = self._get_date_str()
        call_id = self._get_call_id(tool)
        timestamp_iso = datetime.now().isoformat()

        # Date-partitioned directories
        day_logs_dir = self.logs_dir / date_str
        day_images_dir = self.images_dir / date_str
        day_logs_dir.mkdir(parents=True, exist_ok=True)
        day_images_dir.mkdir(parents=True, exist_ok=True)

        saved_images_metadata: List[Dict[str, Any]] = []

        # ── 1. Process Native MCP Content Blocks (Base64 / binary) ──────────────
        for idx, item in enumerate(content_items):
            item_data = getattr(item, "data", None)
            if item_data is None:
                continue

            item_type = getattr(item, "type", "") or ""
            mime = getattr(item, "mimeType", "") or getattr(item, "mime_type", "") or ""
            if "image" not in str(item_type).lower() and "image" not in str(mime).lower():
                continue

            raw_bytes: Optional[bytes] = None
            if isinstance(item_data, bytes):
                raw_bytes = item_data
            elif isinstance(item_data, str):
                try:
                    # Strip data URL header if present
                    b64_str = item_data.split(",")[-1] if "," in item_data else item_data
                    raw_bytes = base64.b64decode(b64_str)
                except Exception as e:
                    logger.debug("Failed to decode base64 image data: %s", e)

            if raw_bytes and len(raw_bytes) > 64:
                ext = ".png"
                if "jpeg" in mime or "jpg" in mime:
                    ext = ".jpg"
                elif "webp" in mime:
                    ext = ".webp"
                elif "gif" in mime:
                    ext = ".gif"

                w, h, fmt = self._get_image_dimensions(raw_bytes)
                if fmt:
                    ext = f".{fmt.lower()}"

                img_filename = f"{call_id}_img{idx}{ext}"
                img_path = day_images_dir / img_filename
                meta_path = day_images_dir / f"{call_id}_img{idx}.meta.json"

                try:
                    with open(img_path, "wb") as f:
                        f.write(raw_bytes)

                    meta = {
                        "call_id": call_id,
                        "server": server,
                        "tool": tool,
                        "timestamp": timestamp_iso,
                        "date": date_str,
                        "source_type": "mcp_content_block",
                        "mime_type": mime or f"image/{ext.lstrip('.')}",
                        "file_path": str(img_path.resolve()),
                        "file_name": img_filename,
                        "file_size_bytes": len(raw_bytes),
                        "width": w,
                        "height": h,
                        "arguments": arguments,
                    }
                    with open(meta_path, "w", encoding="utf-8") as f:
                        json.dump(meta, f, indent=2)

                    saved_images_metadata.append(meta)
                    logger.info("[MCPStorage] Stored native image: %s (%d bytes)", img_path.name, len(raw_bytes))
                except Exception as err:
                    logger.error("[MCPStorage] Failed to save native image %s: %s", img_filename, err)

        # ── 2. Process Image URLs in Response (APOD, Rover, Images, etc.) ────────
        extracted_urls = self._extract_image_urls(structured_data, output_texts)
        for u_idx, img_url in enumerate(extracted_urls):
            try:
                img_bytes = await self._download_image_url(img_url)
                if not img_bytes or len(img_bytes) < 64:
                    continue

                # Parse clean extension and filename
                parsed_path = urllib.parse.urlparse(img_url).path
                raw_stem = Path(parsed_path).stem[:32]
                raw_ext = Path(parsed_path).suffix.lower()
                if not raw_ext or len(raw_ext) > 5:
                    raw_ext = ".jpg"

                w, h, fmt = self._get_image_dimensions(img_bytes)
                if fmt:
                    raw_ext = f".{fmt.lower()}"

                safe_stem = re.sub(r"[^a-zA-Z0-9_]", "_", raw_stem).strip("_") or "image"
                img_filename = f"{call_id}_url{u_idx}_{safe_stem}{raw_ext}"
                img_path = day_images_dir / img_filename
                meta_path = day_images_dir / f"{call_id}_url{u_idx}_{safe_stem}.meta.json"

                with open(img_path, "wb") as f:
                    f.write(img_bytes)

                meta = {
                    "call_id": call_id,
                    "server": server,
                    "tool": tool,
                    "timestamp": timestamp_iso,
                    "date": date_str,
                    "source_type": "downloaded_url",
                    "source_url": img_url,
                    "mime_type": f"image/{raw_ext.lstrip('.')}",
                    "file_path": str(img_path.resolve()),
                    "file_name": img_filename,
                    "file_size_bytes": len(img_bytes),
                    "width": w,
                    "height": h,
                    "arguments": arguments,
                }
                with open(meta_path, "w", encoding="utf-8") as f:
                    json.dump(meta, f, indent=2)

                saved_images_metadata.append(meta)
                logger.info("[MCPStorage] Downloaded & stored image: %s (%d bytes) from %s", img_path.name, len(img_bytes), img_url)
            except Exception as err:
                logger.warning("[MCPStorage] Could not capture image from %s: %s", img_url, err)

        # ── 3. Record Execution Logs (Streaming JSONL & Detailed JSON) ───────────
        detailed_log_filename = f"{call_id}_{tool}.json"
        detailed_log_path = day_logs_dir / detailed_log_filename

        output_preview = ""
        if output_texts:
            output_preview = output_texts[0][:300] if len(output_texts[0]) > 300 else output_texts[0]

        summary_record = {
            "call_id": call_id,
            "timestamp": timestamp_iso,
            "date": date_str,
            "server": server,
            "tool": tool,
            "arguments": arguments,
            "success": not is_error,
            "is_error": is_error,
            "duration_ms": round(duration_ms, 2),
            "saved_images_count": len(saved_images_metadata),
            "saved_images": [m["file_path"] for m in saved_images_metadata],
            "output_preview": output_preview,
            "detailed_log": str(detailed_log_path.resolve()),
        }

        # Append to daily streaming JSONL
        jsonl_path = day_logs_dir / "tool_calls.jsonl"
        try:
            with open(jsonl_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(summary_record) + "\n")
        except Exception as e:
            logger.warning("[MCPStorage] Failed to append to JSONL %s: %s", jsonl_path, e)

        # Write detailed standalone JSON log
        detailed_record = {
            **summary_record,
            "output_full": "\n".join(output_texts),
            "structured_data": structured_data,
            "images_metadata": saved_images_metadata,
        }
        try:
            with open(detailed_log_path, "w", encoding="utf-8") as f:
                json.dump(detailed_record, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.warning("[MCPStorage] Failed to write detailed log %s: %s", detailed_log_path, e)

        return saved_images_metadata


__all__ = ["MCPStorage", "DEFAULT_MCP_STORAGE_DIR"]

