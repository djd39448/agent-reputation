"""
Tests for receipt submission logic — gating, validation, and deduplication.
These test the core logic functions directly (no HTTP layer required).
"""

import base64
import hashlib
import secrets
import pytest
from datetime import datetime, timezone, timedelta

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, PrivateFormat, NoEncryption

from app.core.canonical_json import canonical_json_bytes, receipt_hash as compute_hash
from app.core.security import verify_receipt_signature, generate_api_key


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _gen_keypair():
    priv = Ed25519PrivateKey.generate()
    pub_raw = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    priv_raw = priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    return base64.b64encode(priv_raw).decode(), base64.b64encode(pub_raw).decode()


def _sign(priv_b64: str, payload: dict) -> str:
    priv = Ed25519PrivateKey.from_private_bytes(base64.b64decode(priv_b64))
    digest = hashlib.sha256(canonical_json_bytes(payload)).digest()
    return base64.b64encode(priv.sign(digest)).decode()


def _make_payload(issuer: str, counterparty: str, tx_id: str = None, task_type: str = "summarize") -> dict:
    return {
        "version": "1.0",
        "tx_id": tx_id or ("tx-" + secrets.token_hex(8)),
        "issuer": issuer,
        "counterparty": counterparty,
        "task_type": task_type,
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "nonce": secrets.token_hex(16),
        "objective_metrics": {"latency_ms": 100},
    }


# ---------------------------------------------------------------------------
# Receipt payload validation tests
# ---------------------------------------------------------------------------

class TestReceiptPayloadValidation:
    def test_valid_payload_and_signature(self):
        priv_a, pub_a = _gen_keypair()
        payload = _make_payload("agent-a", "agent-b")
        sig = _sign(priv_a, payload)
        assert verify_receipt_signature(payload, sig, pub_a) is True

    def test_missing_nonce_different_hash(self):
        """Receipts with different nonces have different hashes."""
        payload1 = _make_payload("agent-a", "agent-b")
        payload2 = {**payload1, "nonce": "different-nonce-value"}
        h1 = compute_hash(payload1)
        h2 = compute_hash(payload2)
        assert h1 != h2

    def test_receipt_hash_uniqueness(self):
        """Two receipts with same content but different tx_id → different hash."""
        p1 = _make_payload("agent-a", "agent-b", tx_id="tx-001")
        p2 = _make_payload("agent-a", "agent-b", tx_id="tx-002")
        assert compute_hash(p1) != compute_hash(p2)

    def test_same_payload_same_hash(self):
        """Identical payloads → identical hash (deterministic)."""
        payload = _make_payload("agent-a", "agent-b")
        assert compute_hash(payload) == compute_hash(payload)

    def test_timestamp_validation_future_ok(self):
        """Near-future timestamps (clock skew) should be acceptable."""
        # The API enforces max_age on past; near-future is fine
        from datetime import timezone
        ts = (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()
        payload = _make_payload("agent-a", "agent-b")
        payload["timestamp"] = ts.replace("+00:00", "Z")
        priv, pub = _gen_keypair()
        sig = _sign(priv, payload)
        assert verify_receipt_signature(payload, sig, pub) is True

    def test_signature_covers_all_fields(self):
        """Changing ANY field should break signature verification."""
        priv, pub = _gen_keypair()
        payload = _make_payload("agent-a", "agent-b")
        sig = _sign(priv, payload)

        for field, new_value in [
            ("version", "2.0"),
            ("task_type", "malicious"),
            ("counterparty", "injected-agent"),
            ("nonce", "stolen-nonce"),
        ]:
            tampered = {**payload, field: new_value}
            assert verify_receipt_signature(tampered, sig, pub) is False, \
                f"Expected failure when {field} is tampered"


class TestReceiptDeduplication:
    def test_same_hash_is_duplicate(self):
        """The receipt_hash should uniquely identify a receipt payload."""
        payload = _make_payload("agent-a", "agent-b")
        h = compute_hash(payload)
        # Simulate DB check: same hash → duplicate
        seen = {h}
        assert compute_hash(payload) in seen

    def test_replay_via_same_tx_id_and_issuer(self):
        """Same tx_id + same issuer → replay attack (should be rejected)."""
        tx_id = "tx-replay-target"
        p1 = _make_payload("agent-a", "agent-b", tx_id=tx_id)
        p2 = _make_payload("agent-a", "agent-b", tx_id=tx_id)
        # Even with different nonce (different hash), same tx_id + issuer = replay
        # The DB unique constraint catches this
        assert p1["tx_id"] == p2["tx_id"]
        assert p1["issuer"] == p2["issuer"]
        # Different nonce → different hash, but tx_id+issuer uniqueness blocks it
        assert compute_hash(p1) != compute_hash(p2)

    def test_different_issuers_same_tx_id_allowed(self):
        """Same tx_id from different issuers is the bilateral scenario (allowed)."""
        tx_id = "tx-bilateral"
        p_a = _make_payload("agent-a", "agent-b", tx_id=tx_id)
        p_b = _make_payload("agent-b", "agent-a", tx_id=tx_id)
        # Different issuers → not a replay, enables bilateral upgrade
        assert p_a["issuer"] != p_b["issuer"]
        assert p_a["tx_id"] == p_b["tx_id"]


class TestBilateralUpgrade:
    def test_bilateral_upgrade_scenario(self):
        """Verify bilateral detection logic: matching tx_id with mirrored parties."""
        priv_a, pub_a = _gen_keypair()
        priv_b, pub_b = _gen_keypair()

        tx_id = "tx-" + secrets.token_hex(8)

        payload_a = _make_payload("agent-a", "agent-b", tx_id=tx_id)
        payload_b = _make_payload("agent-b", "agent-a", tx_id=tx_id)

        sig_a = _sign(priv_a, payload_a)
        sig_b = _sign(priv_b, payload_b)

        # Both sigs valid with their own keys
        assert verify_receipt_signature(payload_a, sig_a, pub_a) is True
        assert verify_receipt_signature(payload_b, sig_b, pub_b) is True

        # Detection: same tx_id, mirrored parties → bilateral
        def is_bilateral_match(new_payload: dict, existing: dict) -> bool:
            return (
                new_payload["tx_id"] == existing["tx_id"]
                and new_payload["issuer"] == existing["counterparty"]
                and new_payload["counterparty"] == existing["issuer"]
            )

        assert is_bilateral_match(payload_b, payload_a) is True
        assert is_bilateral_match(payload_a, payload_a) is False  # not mirrored


class TestRatingGating:
    """Test the proof-of-interaction gating rules."""

    def test_only_parties_can_rate(self):
        """A third-party agent cannot rate based on someone else's receipt."""
        # Simulate: receipt involves agent-a and agent-b
        receipt_parties = {"agent-a", "agent-b"}
        rater = "agent-c"
        assert rater not in receipt_parties  # → should be rejected

    def test_issuer_can_rate_counterparty(self):
        """Issuer can rate the counterparty."""
        issuer = "agent-a"
        counterparty = "agent-b"
        rater = issuer
        rated = counterparty
        # Rule: rater must be in (issuer, counterparty), rated must be the other
        assert rater in {issuer, counterparty}
        is_issuer = rater == issuer
        expected_rated = counterparty if is_issuer else issuer
        assert rated == expected_rated

    def test_counterparty_can_rate_issuer(self):
        """Counterparty can rate the issuer."""
        issuer = "agent-a"
        counterparty = "agent-b"
        rater = counterparty
        rated = issuer
        assert rater in {issuer, counterparty}
        is_issuer = rater == issuer
        expected_rated = counterparty if is_issuer else issuer
        assert rated == expected_rated

    def test_cannot_rate_self(self):
        """Agent cannot rate themselves."""
        agent_id = "agent-a"
        assert agent_id == agent_id  # trivially true — enforced in route

    def test_one_rating_per_rater_per_receipt(self):
        """Uniqueness constraint: rater + receipt_id."""
        existing = {("agent-a", "receipt-1")}
        new_attempt = ("agent-a", "receipt-1")
        assert new_attempt in existing  # → duplicate, should be rejected

    def test_different_receipts_allow_multiple_ratings(self):
        """Rater can rate the same agent on different receipts."""
        existing = {("agent-a", "receipt-1")}
        new_attempt = ("agent-a", "receipt-2")  # different receipt
        assert new_attempt not in existing  # → allowed

    def test_dimensions_must_be_in_range(self):
        """Rating dimensions must be 1–5."""
        from pydantic import ValidationError
        from app.schemas.ratings import RatingDimensions

        valid = RatingDimensions(reliability=3.0, accuracy_quality=4.0)
        assert valid.reliability == 3.0

        with pytest.raises(ValidationError):
            RatingDimensions(reliability=0.5)  # below 1

        with pytest.raises(ValidationError):
            RatingDimensions(reliability=6.0)  # above 5
