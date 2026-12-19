"""
A.Y.U. Sentinel In-Memory Asset Loader.

Decrypts AES-256-GCM encrypted `.sen` binary bundles strictly in memory
so plaintext Sentinel HTML/JS/GLSL is never written to disk at runtime.
Falls back to raw `.html` files only when the corresponding `.sen` blob
is absent (local development mode).

Binary format (`AYUS` v1):
    [0..4]   magic bytes: b"AYUS"
    [4]      version byte: 0x01
    [5..17]  12-byte AES-GCM nonce
    [17..]   AES-256-GCM ciphertext + 16-byte authentication tag (zlib payload)
"""

from __future__ import annotations

import mimetypes
import os
import threading
import zlib
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"AYUS"
FORMAT_VERSION = 1
HEADER_SIZE = 4 + 1 + 12  # magic + version + nonce

# Split, XOR-masked 256-bit key shards (reconstructed strictly in memory).
_KEY_MASK = (
    0xA7, 0x3C, 0x91, 0x5E, 0xD2, 0x48, 0x19, 0xF4,
    0x6B, 0x0D, 0xC5, 0x82, 0x37, 0xEA, 0x54, 0x9B,
    0x1F, 0x76, 0xB8, 0x2A, 0xE1, 0x63, 0x4D, 0x8C,
    0x09, 0xFE, 0x52, 0xB3, 0x74, 0x1D, 0xC6, 0x8A,
)
_KEY_SHARD_A = bytes((
    0xE2, 0x75, 0xC8, 0x13, 0x9A, 0x01, 0x54, 0xB1,
    0x2E, 0x44, 0x8C, 0xCF, 0x72, 0xA3, 0x11, 0xDE,
))
_KEY_SHARD_B = bytes((
    0x5A, 0x3F, 0xF1, 0x63, 0xA8, 0x2A, 0x04, 0xC5,
    0x40, 0xB7, 0x1B, 0xF6, 0x3D, 0x54, 0x8F, 0xC3,
))

_CACHE_LOCK = threading.Lock()
_CACHE: dict[Path, tuple[int, bytes, str]] = {}


def derive_default_key() -> bytes:
    """Reconstruct the 32-byte AES-256 key in memory (or use SENTINEL_BUILD_KEY)."""
    env_hex = os.environ.get("SENTINEL_BUILD_KEY", "").strip()
    if env_hex:
        raw = bytes.fromhex(env_hex)
        if len(raw) != 32:
            raise ValueError("SENTINEL_BUILD_KEY must be a 64-character hex string (32 bytes).")
        return raw
    combined = _KEY_SHARD_A + _KEY_SHARD_B
    return bytes(b ^ _KEY_MASK[i] for i, b in enumerate(combined))


def _safe_resolve(sentinel_dir: Path, rel_name: str) -> Path | None:
    root = sentinel_dir.resolve()
    rel = (rel_name or "sentinel.html").split("?", 1)[0].split("#", 1)[0].lstrip("/")
    if not rel:
        rel = "sentinel.html"
    # Prevent direct download of raw encrypted blobs via HTTP path traversal
    if rel.lower().endswith(".sen"):
        return None
    target = (root / rel).resolve()
    if target != root and root not in target.parents:
        return None
    return target


def decrypt_sen_bytes(blob: bytes, key: bytes | None = None) -> bytes:
    """Decrypt and decompress an `AYUS` v1 binary blob strictly in memory."""
    if len(blob) < HEADER_SIZE + 16:
        raise ValueError("Encrypted sentinel blob is too short.")
    if blob[:4] != MAGIC:
        raise ValueError("Invalid sentinel magic header.")
    if blob[4] != FORMAT_VERSION:
        raise ValueError(f"Unsupported sentinel format version: {blob[4]}")
    nonce = blob[5:17]
    ciphertext = blob[17:]
    aesgcm = AESGCM(key if key is not None else derive_default_key())
    compressed = aesgcm.decrypt(nonce, ciphertext, MAGIC + bytes([FORMAT_VERSION]))
    return zlib.decompress(compressed)


def _content_type_for(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".html":
        return "text/html; charset=utf-8"
    if suffix == ".js":
        return "text/javascript; charset=utf-8"
    if suffix == ".css":
        return "text/css; charset=utf-8"
    ctype, _ = mimetypes.guess_type(str(path))
    return ctype or "application/octet-stream"


def load_sentinel_asset(sentinel_dir: Path, rel_name: str) -> tuple[bytes, str] | None:
    """
    Load a Sentinel asset from RAM.
    Prefers `<name>.sen` encrypted blob; falls back to raw `<name>` only if
    the `.sen` file is not present (local development mode).
    """
    target = _safe_resolve(sentinel_dir, rel_name)
    if target is None:
        return None

    # 1. Prefer encrypted .sen bundle
    sen_path = target.with_suffix(".sen")
    if sen_path.is_file():
        mtime_ns = sen_path.stat().st_mtime_ns
        with _CACHE_LOCK:
            cached = _CACHE.get(sen_path)
            if cached and cached[0] == mtime_ns:
                return cached[1], cached[2]
        data = decrypt_sen_bytes(sen_path.read_bytes())
        ctype = _content_type_for(target)
        with _CACHE_LOCK:
            _CACHE[sen_path] = (mtime_ns, data, ctype)
        return data, ctype

    # 2. Local dev fallback (when .sen is not built yet)
    if target.is_file():
        return target.read_bytes(), _content_type_for(target)

    return None

