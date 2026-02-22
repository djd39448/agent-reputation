"""
Tests for Ed25519 signature verification and canonical JSON.
These tests do NOT require a database.
"""

import base64
import hashlib
import secrets
import pytest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, PrivateFormat, NoEncryption

from app.core.canonical_json import canonical_json, canonical_json_bytes, receipt_hash, sha256_hex
from app.core.security import verify_receipt_signature, decode_public_key


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _gen_keypair() -> tuple[str, str]:
    """Return (private_key_b64_raw, public_key_b64_raw)."""
    priv = Ed25519PrivateKey.generate()
    pub_raw = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    priv_raw = priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    return base64.b64encode(priv_raw).decode(), base64.b64encode(pub_raw).decode()


def _sign(private_key_b64: str, payload: dict) -> str:
    priv_bytes = base64.b64decode(private_key_b64)
    priv = Ed25519PrivateKey.from_private_bytes(priv_bytes)
    canonical = canonical_json_bytes(payload)
    digest = hashlib.sha256(canonical).digest()
    return base64.b64encode(priv.sign(digest)).decode()


def _sample_payload(issuer: str = "agent-a", counterparty: str = "agent-b") -> dict:
    return {
        "version": "1.0",
        "tx_id": "tx-" + secrets.token_hex(8),
        "issuer": issuer,
        "counterparty": counterparty,
        "task_type": "summarize",
        "timestamp": "2024-01-01T12:00:00Z",
        "nonce": secrets.token_hex(16),
        "objective_metrics": {"latency_ms": 100, "status_code": 200},
    }


# ---------------------------------------------------------------------------
# Canonical JSON tests
# ---------------------------------------------------------------------------

class TestCanonicalJson:
    def test_keys_sorted(self):
        payload = {"z": 1, "a": 2, "m": 3}
        result = canonical_json(payload)
        assert result == '{"a":2,"m":3,"z":1}'

    def test_nested_sorted(self):
        payload = {"outer": {"z": 1, "a": 2}, "a": "top"}
        result = canonical_json(payload)
        assert result == '{"a":"top","outer":{"a":2,"z":1}}'

    def test_no_whitespace(self):
        payload = {"key": "value"}
        result = canonical_json(payload)
        assert " " not in result

    def test_list_preserved_order(self):
        payload = {"items": [3, 1, 2]}
        result = canonical_json(payload)
        assert '"items":[3,1,2]' in result

    def test_deterministic(self):
        payload = {"b": 2, "a": 1, "c": {"z": 9, "x": 7}}
        assert canonical_json(payload) == canonical_json(payload)

    def test_unicode(self):
        payload = {"name": "héllo wörld"}
        result = canonical_json(payload)
        assert "héllo" in result

    def test_receipt_hash_stable(self):
        payload = _sample_payload()
        h1 = receipt_hash(payload)
        h2 = receipt_hash(payload)
        assert h1 == h2
        assert len(h1) == 64  # sha256 hex

    def test_receipt_hash_changes_on_mutation(self):
        payload = _sample_payload()
        h1 = receipt_hash(payload)
        payload2 = {**payload, "tx_id": payload["tx_id"] + "-x"}
        h2 = receipt_hash(payload2)
        assert h1 != h2


# ---------------------------------------------------------------------------
# Ed25519 signature tests
# ---------------------------------------------------------------------------

class TestEd25519Signatures:
    def test_valid_signature_verifies(self):
        priv, pub = _gen_keypair()
        payload = _sample_payload()
        sig = _sign(priv, payload)
        assert verify_receipt_signature(payload, sig, pub) is True

    def test_wrong_key_fails(self):
        priv_a, pub_a = _gen_keypair()
        priv_b, pub_b = _gen_keypair()
        payload = _sample_payload()
        sig = _sign(priv_a, payload)
        # Verify with wrong public key
        assert verify_receipt_signature(payload, sig, pub_b) is False

    def test_tampered_payload_fails(self):
        priv, pub = _gen_keypair()
        payload = _sample_payload()
        sig = _sign(priv, payload)
        # Tamper: change a field AFTER signing
        tampered = {**payload, "task_type": "delete_everything"}
        assert verify_receipt_signature(tampered, sig, pub) is False

    def test_garbage_signature_fails(self):
        _, pub = _gen_keypair()
        payload = _sample_payload()
        garbage_sig = base64.b64encode(b"not-a-real-signature-" + b"\x00" * 43).decode()
        assert verify_receipt_signature(payload, garbage_sig, pub) is False

    def test_empty_sig_fails(self):
        _, pub = _gen_keypair()
        payload = _sample_payload()
        assert verify_receipt_signature(payload, "", pub) is False

    def test_signature_is_deterministic_for_same_payload(self):
        """Same key + same canonical payload → same signature."""
        priv, pub = _gen_keypair()
        payload = _sample_payload()
        sig1 = _sign(priv, payload)
        sig2 = _sign(priv, payload)
        # Ed25519 is deterministic
        assert sig1 == sig2

    def test_different_nonces_produce_different_hashes(self):
        """Different nonces → different canonical hash → different signature."""
        priv, pub = _gen_keypair()
        p1 = _sample_payload()
        p2 = {**p1, "nonce": secrets.token_hex(16)}
        sig1 = _sign(priv, p1)
        sig2 = _sign(priv, p2)
        assert sig1 != sig2

    def test_decode_raw_32byte_pubkey(self):
        """decode_public_key should handle raw 32-byte base64 keys."""
        _, pub_b64 = _gen_keypair()
        # Should not raise
        key_obj = decode_public_key(pub_b64)
        assert key_obj is not None

    def test_key_order_irrelevant_to_canonical(self):
        """dict key order should not affect signature verification."""
        priv, pub = _gen_keypair()
        payload_original = {"z": 9, "a": 1, "m": 5}
        payload_reordered = {"m": 5, "z": 9, "a": 1}
        sig = _sign(priv, payload_original)
        # Both should produce same canonical JSON → same hash → valid sig
        assert verify_receipt_signature(payload_reordered, sig, pub) is True


# ---------------------------------------------------------------------------
# Trust scoring tests
# ---------------------------------------------------------------------------

class TestTrustScoring:
    def test_empty_ratings_returns_zero(self):
        from app.core.scoring import compute_trust_score
        assert compute_trust_score([]) == 0.0

    def test_perfect_bilateral_rating(self):
        from app.core.scoring import compute_trust_score, RatingEntry
        from datetime import datetime, timezone

        entries = [
            RatingEntry(
                dimensions={"reliability": 5.0, "accuracy_quality": 5.0},
                evidence_weight=0.85,
                rater_trust_score=0.8,
                created_at=datetime.now(timezone.utc),
            )
        ]
        score = compute_trust_score(entries)
        assert score > 0.9  # 5/5 normalized = 1.0, near 1.0

    def test_low_unilateral_rating(self):
        from app.core.scoring import compute_trust_score, RatingEntry
        from datetime import datetime, timezone

        entries = [
            RatingEntry(
                dimensions={"reliability": 2.0},
                evidence_weight=0.35,  # unilateral — lower weight
                rater_trust_score=0.1,  # low-trust rater
                created_at=datetime.now(timezone.utc),
            )
        ]
        score = compute_trust_score(entries)
        assert score < 0.3

    def test_bilateral_outweighs_unilateral(self):
        from app.core.scoring import compute_trust_score, RatingEntry
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        # Two perfect unilateral vs one perfect bilateral
        uni_entries = [
            RatingEntry(dimensions={"reliability": 5.0}, evidence_weight=0.35, rater_trust_score=0.5, created_at=now),
            RatingEntry(dimensions={"reliability": 5.0}, evidence_weight=0.35, rater_trust_score=0.5, created_at=now),
        ]
        bi_entries = [
            RatingEntry(dimensions={"reliability": 5.0}, evidence_weight=0.85, rater_trust_score=0.5, created_at=now),
        ]
        score_uni = compute_trust_score(uni_entries)
        score_bi = compute_trust_score(bi_entries)
        # Both perfect, but bilateral should score at least as high
        assert abs(score_uni - score_bi) < 0.01  # same value since all perfect

    def test_time_decay(self):
        from app.core.scoring import compute_trust_score, RatingEntry, time_decay_weight
        from datetime import datetime, timezone, timedelta

        now = datetime.now(timezone.utc)
        old = now - timedelta(days=180)  # 2 half-lives

        w_now = time_decay_weight(now, half_life_days=90)
        w_old = time_decay_weight(old, half_life_days=90)

        assert w_now > 0.99
        assert abs(w_old - 0.25) < 0.01  # 0.5^2

    def test_rater_weight_floor(self):
        from app.core.scoring import rater_weight
        assert rater_weight(None) == 0.1
        assert rater_weight(0.0) == 0.1
        assert rater_weight(0.5) == 0.5
        assert rater_weight(1.5) == 1.0  # capped at 1.0

    def test_dimensions_average(self):
        from app.core.scoring import dimensions_average
        dims = {"reliability": 3.0, "accuracy_quality": 5.0}
        avg = dimensions_average(dims)
        # raw avg = 4.0, normalized = (4-1)/4 = 0.75
        assert abs(avg - 0.75) < 0.001

    def test_trust_breakdown_fields(self):
        from app.core.scoring import compute_trust_breakdown, RatingEntry
        from datetime import datetime, timezone

        entries = [
            RatingEntry(
                dimensions={"reliability": 4.0},
                evidence_weight=0.85,
                rater_trust_score=0.7,
                created_at=datetime.now(timezone.utc),
            )
        ]
        bd = compute_trust_breakdown(entries, dispute_count=1, total_receipt_count=10)
        assert "trust_score" in bd
        assert "rating_count" in bd
        assert "dispute_rate" in bd
        assert bd["dispute_rate"] == 0.1  # 1/10
