"""Output spill policy plugin for DevAgent.

Prevents oversized tool/command outputs from exhausting the context window by
persisting full text to disk and returning a bounded head+tail preview.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path


def spill_large_output(
    text: str,
    *,
    spill_dir: Path,
    max_chars: int = 8_000,
    head_chars: int = 3_000,
    tail_chars: int = 1_500,
    label: str = "tool_output",
) -> str:
    """Return `text` unchanged if within `max_chars`; otherwise write full output to disk."""
    raw = str(text or "")
    if len(raw) <= max_chars:
        return raw

    spill_dir = Path(spill_dir)
    spill_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:10]
    safe_label = "".join(c if c.isalnum() or c in "_-" else "_" for c in label)[:32] or "output"
    out_path = spill_dir / f"{safe_label}_{int(time.time())}_{digest}.log"
    out_path.write_text(raw, encoding="utf-8", errors="replace")

    head = raw[:head_chars].rstrip()
    tail = raw[-tail_chars:].lstrip() if tail_chars > 0 else ""
    elided = len(raw) - len(head) - len(tail)
    return (
        f"{head}\n\n"
        f"...[{elided:,} chars spilled to {out_path.as_posix()} — inspect with read_file]...\n\n"
        f"{tail}"
    )

