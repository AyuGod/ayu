"""
A.Y.U. Sentinel Binary Packer.

Safely strips HTML comments and redundant whitespace, compresses with zlib,
and encrypts `sentinel.html` & `ayu.html` into AES-256-GCM `.sen` binary blobs
that `src/face/sentinel_loader.py` decrypts strictly in memory.

Usage:
    python scripts/pack_sentinel.py
    python scripts/pack_sentinel.py --verify
    python scripts/pack_sentinel.py --src /path/to/private/sentinel --out src/face/sentinel
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import zlib
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from face.sentinel_loader import (  # noqa: E402
    FORMAT_VERSION,
    MAGIC,
    decrypt_sen_bytes,
    derive_default_key,
)

DEFAULT_FILES = ("sentinel.html", "ayu.html")
_HTML_COMMENT_RE = re.compile(r"<!--(?!\[if|\s*<!).*?-->", re.DOTALL)


def safe_minify_html(raw: str) -> bytes:
    """
    Strip HTML comments and empty lines safely without altering inline
    JavaScript syntax or GLSL shader template strings.
    """
    cleaned = _HTML_COMMENT_RE.sub("", raw)
    lines = [line.rstrip() for line in cleaned.splitlines()]
    compact = [line for line in lines if line.strip() != ""]
    return ("\n".join(compact) + "\n").encode("utf-8")


def encrypt_to_sen(payload: bytes, key: bytes) -> bytes:
    """Compress with zlib level 9 and encrypt with AES-256-GCM (`AYUS` v1)."""
    compressed = zlib.compress(payload, level=9)
    nonce = os.urandom(12)
    aad = MAGIC + bytes([FORMAT_VERSION])
    ciphertext = AESGCM(key).encrypt(nonce, compressed, aad)
    return aad + nonce + ciphertext


def pack_file(src_path: Path, out_path: Path, key: bytes, verify: bool) -> None:
    raw_text = src_path.read_text(encoding="utf-8")
    payload = safe_minify_html(raw_text)
    blob = encrypt_to_sen(payload, key)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(blob)

    raw_size = len(raw_text.encode("utf-8"))
    print(
        f"[PACK] {src_path.name} -> {out_path.name} "
        f"({raw_size:,} B -> {len(payload):,} B -> {len(blob):,} B encrypted)"
    )

    if verify:
        recovered = decrypt_sen_bytes(out_path.read_bytes(), key=key)
        expected_hash = hashlib.sha256(payload).hexdigest()
        actual_hash = hashlib.sha256(recovered).hexdigest()
        if expected_hash != actual_hash:
            raise RuntimeError(f"Round-trip verification failed for {out_path.name}")
        print(f"[OK]   Verified {out_path.name} SHA-256: {actual_hash[:16]}...")


def main() -> int:
    parser = argparse.ArgumentParser(description="Pack Sentinel HTML files into encrypted .sen blobs.")
    parser.add_argument(
        "--src",
        type=Path,
        default=REPO_ROOT / "src" / "face" / "sentinel",
        help="Directory containing readable sentinel.html and ayu.html.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=REPO_ROOT / "src" / "face" / "sentinel",
        help="Output directory for encrypted .sen files.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify AES-256-GCM decryption and SHA-256 integrity after packing.",
    )
    args = parser.parse_args()

    key = derive_default_key()
    packed = 0

    for name in DEFAULT_FILES:
        src_file = args.src / name
        if not src_file.is_file():
            print(f"[SKIP] Missing source file: {src_file}")
            continue
        out_file = args.out / Path(name).with_suffix(".sen").name
        pack_file(src_file, out_file, key, verify=args.verify)
        packed += 1

    if packed == 0:
        print("[WARN] No Sentinel HTML files found to pack.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
