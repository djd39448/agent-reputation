"""
Canonical JSON serialization for receipt signing.

Rules:
- Keys sorted alphabetically (recursive)
- No extra whitespace
- UTF-8 encoded
- Numbers as-is (no trailing zeros)
"""

import json
import hashlib
from typing import Any


def _canonicalize(obj: Any) -> Any:
    """Recursively sort dict keys for canonical form."""
    if isinstance(obj, dict):
        return {k: _canonicalize(v) for k, v in sorted(obj.items())}
    if isinstance(obj, list):
        return [_canonicalize(item) for item in obj]
    return obj


def canonical_json(payload: dict) -> str:
    """Return canonical JSON string (sorted keys, no extra whitespace)."""
    return json.dumps(_canonicalize(payload), separators=(",", ":"), ensure_ascii=False)


def canonical_json_bytes(payload: dict) -> bytes:
    """Return canonical JSON as UTF-8 bytes."""
    return canonical_json(payload).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    """Return hex-encoded SHA-256 digest."""
    return hashlib.sha256(data).hexdigest()


def receipt_hash(payload: dict) -> str:
    """Compute the canonical receipt hash."""
    return sha256_hex(canonical_json_bytes(payload))
