"""
Pytest configuration + fixtures for Proof API tests.

Uses an in-memory SQLite database to avoid requiring a running Postgres.
Note: JSONB is emulated as JSON in SQLite (no JSONB operators, so discovery
tests using JSONB operators are excluded from the SQLite suite).
"""

import base64
import hashlib
import secrets
from datetime import datetime, timezone
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import StaticPool

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, PrivateFormat, NoEncryption

# Override DB before importing app
import os
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["REDIS_URL"] = "memory://"
os.environ["ADMIN_TOKEN"] = "test-admin-token"

from app.main import app
from app.db.models import Base
from app.db.session import get_db
from app.core.canonical_json import canonical_json_bytes, receipt_hash as compute_hash
from app.core.security import generate_api_key


# ---------------------------------------------------------------------------
# SQLite test engine (in-memory, JSONB replaced with JSON)
# ---------------------------------------------------------------------------

def _sqlite_json_workaround():
    """Replace JSONB with JSON for SQLite compatibility."""
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy import JSON

    # Monkey-patch JSONB to JSON for SQLite
    import app.db.models as models_module
    for attr_name in dir(models_module):
        pass  # models use JSONB directly; we handle at engine level


TEST_DB_URL = "sqlite://"

engine = create_engine(
    TEST_DB_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)

# SQLite doesn't have JSONB natively; we need to handle this
# The models use postgresql.JSONB which won't work directly on SQLite
# We'll create the tables using a modified approach

from sqlalchemy import Column, String, Float, Text, DateTime, JSON, Enum as SaEnum
from sqlalchemy.orm import declarative_base
import uuid

TestBase = declarative_base()


class TestAgent(TestBase):
    __tablename__ = "agents"
    from sqlalchemy import Column, String, Float, Text, DateTime, JSON
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    handle = Column(String(128), unique=True, nullable=False)
    display_name = Column(String(256), nullable=False)
    public_key = Column(Text, nullable=False)
    api_key_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    metadata_ = Column("metadata", JSON, nullable=True)
    status = Column(String, default="active")
    verification_level = Column(String, default="none")
    trust_score = Column(Float, default=0.0)
    trust_score_updated_at = Column(DateTime(timezone=True), nullable=True)


class TestInteractionReceipt(TestBase):
    __tablename__ = "interaction_receipts"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    tx_id = Column(String(256), nullable=False)
    issuer_agent_id = Column(String, nullable=False)
    counterparty_agent_id = Column(String, nullable=False)
    task_type = Column(String(128), nullable=False)
    claim = Column(JSON, nullable=True)
    result = Column(JSON, nullable=True)
    issued_at = Column(DateTime(timezone=True), nullable=False)
    signature = Column(Text, nullable=False)
    receipt_hash = Column(String(64), unique=True, nullable=False)
    confidence_weight = Column(Float, default=0.35)
    evidence_level = Column(String, default="unilateral")
    bilateral_receipt_id = Column(String, nullable=True)


class TestRating(TestBase):
    __tablename__ = "ratings"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    rater_agent_id = Column(String, nullable=False)
    rated_agent_id = Column(String, nullable=False)
    receipt_id = Column(String, nullable=False)
    dimensions = Column(JSON, nullable=False)
    overall = Column(Float, nullable=True)
    comment = Column(String(1000), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    status = Column(String, default="active")


class TestDispute(TestBase):
    __tablename__ = "disputes"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    receipt_id = Column(String, nullable=False)
    raised_by_agent_id = Column(String, nullable=False)
    reason_code = Column(String, nullable=False)
    details = Column(Text, nullable=True)
    status = Column(String, default="open")
    resolution = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TestAgentRiskSignal(TestBase):
    __tablename__ = "agent_risk_signals"
    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id = Column(String, nullable=False)
    signal_type = Column(String, nullable=False)
    score = Column(Float, nullable=False)
    evidence = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


TestBase.metadata.create_all(bind=engine)
TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def db() -> Generator[Session, None, None]:
    """Provide a test database session."""
    # Drop and recreate tables for each test
    TestBase.metadata.drop_all(bind=engine)
    TestBase.metadata.create_all(bind=engine)
    session = TestSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(scope="function")
def client(db: Session) -> Generator[TestClient, None, None]:
    """Provide a FastAPI test client with DB override."""
    # We need to patch the DB models used in routes with test-compatible ones
    # For route testing we'll use the real app but with sqlite
    # This requires patching the ORM models — instead, use direct DB access in tests

    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db

    # Also patch the ORM models in the routes to use test models
    # Instead of complex patching, we'll test via the DB fixture directly
    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Key generation helpers (available to all tests)
# ---------------------------------------------------------------------------

def gen_keypair() -> tuple[str, str]:
    """Return (private_b64, public_b64) raw 32-byte Ed25519."""
    priv = Ed25519PrivateKey.generate()
    pub_raw = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    priv_raw = priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    return base64.b64encode(priv_raw).decode(), base64.b64encode(pub_raw).decode()


def sign_payload(priv_b64: str, payload: dict) -> str:
    priv_bytes = base64.b64decode(priv_b64)
    priv = Ed25519PrivateKey.from_private_bytes(priv_bytes)
    digest = hashlib.sha256(canonical_json_bytes(payload)).digest()
    return base64.b64encode(priv.sign(digest)).decode()


def make_agent_in_db(db: Session, handle: str = None) -> tuple[object, str, str, str]:
    """
    Create an agent directly in the test DB.
    Returns (agent_row, raw_api_key, priv_b64, pub_b64).
    """
    priv, pub = gen_keypair()
    raw_key, hashed = generate_api_key()
    handle = handle or "test-agent-" + secrets.token_hex(4)
    agent = TestAgent(
        handle=handle,
        display_name=f"Test Agent {handle}",
        public_key=pub,
        api_key_hash=hashed,
    )
    db.add(agent)
    db.commit()
    db.refresh(agent)
    return agent, raw_key, priv, pub


@pytest.fixture
def keypair():
    return gen_keypair()
