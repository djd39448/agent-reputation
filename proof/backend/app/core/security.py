"""
Security utilities: API key generation, hashing, Ed25519 signature verification.
"""

import base64
import hashlib
import secrets
from typing import Optional

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_der_public_key,
)
from cryptography.exceptions import InvalidSignature

from app.core.canonical_json import canonical_json_bytes, sha256_hex


# ---------------------------------------------------------------------------
# API key handling
# ---------------------------------------------------------------------------

def generate_api_key() -> tuple[str, str]:
    """
    Return (raw_key, hashed_key).
    raw_key is shown once to the user; hashed_key is stored.
    """
    raw = "proof_" + secrets.token_urlsafe(32)
    hashed = _hash_api_key(raw)
    return raw, hashed


def _hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def verify_api_key(raw_key: str, stored_hash: str) -> bool:
    return secrets.compare_digest(_hash_api_key(raw_key), stored_hash)


# ---------------------------------------------------------------------------
# Ed25519 public key handling
# ---------------------------------------------------------------------------

def decode_public_key(b64_key: str) -> Ed25519PublicKey:
    """
    Decode a base64-encoded Ed25519 public key.
    Accepts both raw 32-byte keys and DER-encoded SubjectPublicKeyInfo.
    """
    key_bytes = base64.b64decode(b64_key)

    if len(key_bytes) == 32:
        # Raw 32-byte Ed25519 public key — wrap in SubjectPublicKeyInfo DER
        # OID 1.3.101.112 for Ed25519
        der_prefix = bytes.fromhex("302a300506032b6570032100")
        der_bytes = der_prefix + key_bytes
        return load_der_public_key(der_bytes)  # type: ignore[return-value]

    # Assume DER-encoded SubjectPublicKeyInfo
    return load_der_public_key(key_bytes)  # type: ignore[return-value]


def verify_receipt_signature(
    payload: dict,
    signature_b64: str,
    public_key_b64: str,
) -> bool:
    """
    Verify that signature_b64 is a valid Ed25519 signature of
    sha256(canonical_json(payload)) using the stored public key.

    Returns True if valid, False otherwise.
    """
    try:
        pub_key = decode_public_key(public_key_b64)
        canonical = canonical_json_bytes(payload)
        digest = hashlib.sha256(canonical).digest()
        sig_bytes = base64.b64decode(signature_b64)
        pub_key.verify(sig_bytes, digest)
        return True
    except (InvalidSignature, Exception):
        return False


def encode_public_key_raw(public_key: Ed25519PublicKey) -> str:
    """Export public key as base64-encoded raw 32 bytes."""
    raw = public_key.public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode("utf-8")


# ---------------------------------------------------------------------------
# Admin token check
# ---------------------------------------------------------------------------

def verify_admin_token(token: str, admin_token: str) -> bool:
    return secrets.compare_digest(token, admin_token)
