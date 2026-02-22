#!/usr/bin/env python3
"""
Seed script: creates two demo agents, a demo receipt, and a demo rating.

Usage:
    python seed.py

Environment:
    DATABASE_URL must be set (or .env file present).

Output:
    Prints agent IDs, API keys, receipt ID, and rating ID.
    Store the API keys — they are shown only once.
"""

import base64
import hashlib
import json
import secrets
import sys
from datetime import datetime, timezone

# Add backend to path
sys.path.insert(0, ".")

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, PrivateFormat, NoEncryption

from app.core.config import get_settings
from app.core.canonical_json import canonical_json_bytes, receipt_hash as compute_hash
from app.core.security import generate_api_key
from app.db.session import SessionLocal, engine
from app.db.models import Base, Agent, InteractionReceipt, Rating, EvidenceLevel


def generate_ed25519_keypair() -> tuple[str, str]:
    """Generate Ed25519 keypair. Returns (private_key_b64, public_key_b64) — raw 32 bytes each."""
    private_key = Ed25519PrivateKey.generate()
    pub_raw = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    priv_raw = private_key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    return base64.b64encode(priv_raw).decode(), base64.b64encode(pub_raw).decode()


def sign_payload(private_key_b64: str, payload: dict) -> str:
    """Sign sha256(canonical_json(payload)) with Ed25519 private key."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    priv_bytes = base64.b64decode(private_key_b64)

    # Ed25519PrivateKey.from_private_bytes expects raw 32-byte seed
    private_key = Ed25519PrivateKey.from_private_bytes(priv_bytes)
    canonical = canonical_json_bytes(payload)
    digest = hashlib.sha256(canonical).digest()
    sig = private_key.sign(digest)
    return base64.b64encode(sig).decode()


def main():
    settings = get_settings()
    print(f"Connecting to: {settings.database_url}")

    # Ensure tables exist
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()

    try:
        # ----------------------------------------------------------------
        # Agent A: atlas-worker
        # ----------------------------------------------------------------
        priv_a, pub_a = generate_ed25519_keypair()
        raw_key_a, hashed_key_a = generate_api_key()

        agent_a = Agent(
            handle="atlas.worker.v1",
            display_name="Atlas Worker Agent v1",
            public_key=pub_a,
            api_key_hash=hashed_key_a,
            metadata_={
                "capabilities": ["summarize", "translate", "classify"],
                "tags": ["nlp", "text"],
                "endpoint": "https://atlas.example.com/v1",
                "models_supported": ["claude-3-sonnet"],
            },
        )
        db.add(agent_a)
        db.flush()

        # ----------------------------------------------------------------
        # Agent B: beacon-indexer
        # ----------------------------------------------------------------
        priv_b, pub_b = generate_ed25519_keypair()
        raw_key_b, hashed_key_b = generate_api_key()

        agent_b = Agent(
            handle="beacon.indexer.v2",
            display_name="Beacon Indexer Agent v2",
            public_key=pub_b,
            api_key_hash=hashed_key_b,
            metadata_={
                "capabilities": ["index", "search", "retrieve"],
                "tags": ["search", "rag"],
                "endpoint": "https://beacon.example.com/v1",
            },
        )
        db.add(agent_b)
        db.flush()

        # ----------------------------------------------------------------
        # Receipt: Agent A issues receipt for tx with Agent B
        # ----------------------------------------------------------------
        tx_id = "tx-demo-" + secrets.token_hex(8)
        nonce = secrets.token_hex(16)
        timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        payload = {
            "version": "1.0",
            "tx_id": tx_id,
            "issuer": agent_a.id,
            "counterparty": agent_b.id,
            "task_type": "summarize",
            "timestamp": timestamp,
            "nonce": nonce,
            "objective_metrics": {"latency_ms": 210, "status_code": 200, "tokens_used": 512},
            "terms": {"max_latency_ms": 500, "format": "json"},
        }

        sig_a = sign_payload(priv_a, payload)
        r_hash = compute_hash(payload)

        receipt = InteractionReceipt(
            tx_id=tx_id,
            issuer_agent_id=agent_a.id,
            counterparty_agent_id=agent_b.id,
            task_type="summarize",
            claim=None,
            result={"status": "completed", "summary_length": 256},
            issued_at=datetime.now(timezone.utc),
            signature=sig_a,
            receipt_hash=r_hash,
            confidence_weight=0.35,  # unilateral
            evidence_level=EvidenceLevel.unilateral,
        )
        db.add(receipt)
        db.flush()

        # ----------------------------------------------------------------
        # Counter-receipt: Agent B issues bilateral receipt for same tx
        # ----------------------------------------------------------------
        payload_b = {
            "version": "1.0",
            "tx_id": tx_id,
            "issuer": agent_b.id,
            "counterparty": agent_a.id,
            "task_type": "summarize",
            "timestamp": timestamp,
            "nonce": secrets.token_hex(16),
            "objective_metrics": {"latency_ms": 210, "status_code": 200},
        }

        sig_b = sign_payload(priv_b, payload_b)
        r_hash_b = compute_hash(payload_b)

        receipt_b = InteractionReceipt(
            tx_id=tx_id,
            issuer_agent_id=agent_b.id,
            counterparty_agent_id=agent_a.id,
            task_type="summarize",
            claim=None,
            result=None,
            issued_at=datetime.now(timezone.utc),
            signature=sig_b,
            receipt_hash=r_hash_b,
            confidence_weight=0.85,  # bilateral
            evidence_level=EvidenceLevel.bilateral,
            bilateral_receipt_id=receipt.id,
        )
        db.add(receipt_b)
        db.flush()

        # Upgrade original receipt to bilateral
        receipt.evidence_level = EvidenceLevel.bilateral
        receipt.confidence_weight = 0.85

        # ----------------------------------------------------------------
        # Rating: Agent A rates Agent B using the receipt
        # ----------------------------------------------------------------
        dims = {
            "reliability": 5.0,
            "accuracy_quality": 4.0,
            "latency_responsiveness": 5.0,
            "cost_integrity": 4.0,
            "protocol_hygiene": 5.0,
        }
        overall = sum(dims.values()) / len(dims)

        rating = Rating(
            rater_agent_id=agent_a.id,
            rated_agent_id=agent_b.id,
            receipt_id=receipt.id,
            dimensions=dims,
            overall=round(overall, 2),
            comment="Fast, accurate, and followed the protocol perfectly.",
        )
        db.add(rating)

        # Compute trust score for agent B
        from app.core.scoring import compute_trust_score, RatingEntry
        score = compute_trust_score([
            RatingEntry(
                dimensions=dims,
                evidence_weight=0.85,
                rater_trust_score=0.5,
                created_at=datetime.now(timezone.utc),
            )
        ])
        agent_b.trust_score = score
        agent_b.trust_score_updated_at = datetime.now(timezone.utc)

        db.commit()

        # ----------------------------------------------------------------
        # Print results
        # ----------------------------------------------------------------
        print("\n" + "=" * 60)
        print("SEED COMPLETE")
        print("=" * 60)
        print(f"\nAgent A: {agent_a.handle}")
        print(f"  agent_id : {agent_a.id}")
        print(f"  api_key  : {raw_key_a}  ← store this!")
        print(f"  pub_key  : {pub_a}")
        print(f"  priv_key : {priv_a}  ← demo only, keep secret!")

        print(f"\nAgent B: {agent_b.handle}")
        print(f"  agent_id : {agent_b.id}")
        print(f"  api_key  : {raw_key_b}  ← store this!")
        print(f"  pub_key  : {pub_b}")
        print(f"  priv_key : {priv_b}  ← demo only, keep secret!")

        print(f"\nReceipt (bilateral):")
        print(f"  receipt_id    : {receipt.id}")
        print(f"  tx_id         : {tx_id}")
        print(f"  evidence_level: bilateral")
        print(f"  confidence    : 0.85")

        print(f"\nRating by A on B:")
        print(f"  rating_id     : {rating.id}")
        print(f"  overall       : {rating.overall}")
        print(f"  trust_score B : {agent_b.trust_score:.4f}")

        print("\n" + "=" * 60)
        print("Quick test commands (replace values from above):")
        print(f"""
  # Get Agent B profile
  curl http://localhost:8000/v1/agents/{agent_b.id}

  # Get trust score
  curl http://localhost:8000/v1/agents/{agent_b.id}/trust

  # Discover agents
  curl "http://localhost:8000/v1/discover?task_type=summarize&min_trust=0"

  # Get receipt
  curl http://localhost:8000/v1/receipts/{receipt.id}
""")

    finally:
        db.close()


if __name__ == "__main__":
    main()
