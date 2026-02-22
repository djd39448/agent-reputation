"""
SQLAlchemy ORM models for Proof platform.
"""

import uuid
from datetime import datetime, timezone
from enum import Enum as PyEnum

from sqlalchemy import (
    Column,
    String,
    Float,
    Text,
    DateTime,
    Enum,
    ForeignKey,
    UniqueConstraint,
    Index,
    Boolean,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship, declarative_base

Base = declarative_base()


def _uuid():
    return str(uuid.uuid4())


def _now():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class AgentStatus(str, PyEnum):
    active = "active"
    suspended = "suspended"


class VerificationLevel(str, PyEnum):
    none = "none"
    verified_kyc = "verified_kyc"
    verified_escrow = "verified_escrow"


class EvidenceLevel(str, PyEnum):
    unilateral = "unilateral"
    bilateral = "bilateral"
    platform_verified = "platform_verified"


class RatingStatus(str, PyEnum):
    active = "active"
    flagged = "flagged"
    removed = "removed"


class DisputeStatus(str, PyEnum):
    open = "open"
    resolved = "resolved"
    rejected = "rejected"


class DisputeReasonCode(str, PyEnum):
    not_me = "not_me"
    forged = "forged"
    incomplete = "incomplete"
    performance_dispute = "performance_dispute"


class RiskSignalType(str, PyEnum):
    sybil_cluster = "sybil_cluster"
    collusion_ring = "collusion_ring"
    spam_ratings = "spam_ratings"
    anomaly_velocity = "anomaly_velocity"


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------

class Agent(Base):
    __tablename__ = "agents"

    id = Column(String, primary_key=True, default=_uuid)
    handle = Column(String(128), unique=True, nullable=False, index=True)
    display_name = Column(String(256), nullable=False)
    public_key = Column(Text, nullable=False)
    api_key_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    metadata_ = Column("metadata", JSONB, nullable=True)
    status = Column(Enum(AgentStatus), default=AgentStatus.active, nullable=False)
    verification_level = Column(
        Enum(VerificationLevel), default=VerificationLevel.none, nullable=False
    )
    trust_score = Column(Float, default=0.0, nullable=False)
    trust_score_updated_at = Column(DateTime(timezone=True), nullable=True)

    receipts_issued = relationship(
        "InteractionReceipt",
        foreign_keys="InteractionReceipt.issuer_agent_id",
        back_populates="issuer",
    )
    receipts_received = relationship(
        "InteractionReceipt",
        foreign_keys="InteractionReceipt.counterparty_agent_id",
        back_populates="counterparty",
    )
    ratings_given = relationship(
        "Rating", foreign_keys="Rating.rater_agent_id", back_populates="rater"
    )
    ratings_received = relationship(
        "Rating", foreign_keys="Rating.rated_agent_id", back_populates="rated_agent"
    )
    risk_signals = relationship("AgentRiskSignal", back_populates="agent")


# ---------------------------------------------------------------------------
# InteractionReceipt
# ---------------------------------------------------------------------------

class InteractionReceipt(Base):
    __tablename__ = "interaction_receipts"

    id = Column(String, primary_key=True, default=_uuid)
    tx_id = Column(String(256), nullable=False, index=True)
    issuer_agent_id = Column(String, ForeignKey("agents.id"), nullable=False, index=True)
    counterparty_agent_id = Column(
        String, ForeignKey("agents.id"), nullable=False, index=True
    )
    task_type = Column(String(128), nullable=False, index=True)
    claim = Column(JSONB, nullable=True)
    result = Column(JSONB, nullable=True)
    issued_at = Column(DateTime(timezone=True), nullable=False)
    signature = Column(Text, nullable=False)
    receipt_hash = Column(String(64), unique=True, nullable=False, index=True)
    confidence_weight = Column(Float, nullable=False, default=0.35)
    evidence_level = Column(
        Enum(EvidenceLevel), default=EvidenceLevel.unilateral, nullable=False
    )
    # Points to the matching bilateral receipt (if any)
    bilateral_receipt_id = Column(String, ForeignKey("interaction_receipts.id"), nullable=True)

    issuer = relationship(
        "Agent", foreign_keys=[issuer_agent_id], back_populates="receipts_issued"
    )
    counterparty = relationship(
        "Agent",
        foreign_keys=[counterparty_agent_id],
        back_populates="receipts_received",
    )
    ratings = relationship("Rating", back_populates="receipt")
    disputes = relationship("Dispute", back_populates="receipt")

    __table_args__ = (
        # Prevent replay: same tx_id from same issuer is duplicate
        UniqueConstraint("tx_id", "issuer_agent_id", name="uq_receipt_tx_issuer"),
        Index("ix_receipts_counterparty_task", "counterparty_agent_id", "task_type"),
    )


# ---------------------------------------------------------------------------
# Rating
# ---------------------------------------------------------------------------

class Rating(Base):
    __tablename__ = "ratings"

    id = Column(String, primary_key=True, default=_uuid)
    rater_agent_id = Column(String, ForeignKey("agents.id"), nullable=False, index=True)
    rated_agent_id = Column(String, ForeignKey("agents.id"), nullable=False, index=True)
    receipt_id = Column(
        String, ForeignKey("interaction_receipts.id"), nullable=False, index=True
    )
    dimensions = Column(JSONB, nullable=False)
    overall = Column(Float, nullable=True)  # optional computed field
    comment = Column(String(1000), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    status = Column(Enum(RatingStatus), default=RatingStatus.active, nullable=False)

    rater = relationship("Agent", foreign_keys=[rater_agent_id], back_populates="ratings_given")
    rated_agent = relationship(
        "Agent", foreign_keys=[rated_agent_id], back_populates="ratings_received"
    )
    receipt = relationship("InteractionReceipt", back_populates="ratings")

    __table_args__ = (
        # One rating per rater per receipt
        UniqueConstraint("rater_agent_id", "receipt_id", name="uq_rating_rater_receipt"),
    )


# ---------------------------------------------------------------------------
# Dispute
# ---------------------------------------------------------------------------

class Dispute(Base):
    __tablename__ = "disputes"

    id = Column(String, primary_key=True, default=_uuid)
    receipt_id = Column(
        String, ForeignKey("interaction_receipts.id"), nullable=False, index=True
    )
    raised_by_agent_id = Column(String, ForeignKey("agents.id"), nullable=False)
    reason_code = Column(Enum(DisputeReasonCode), nullable=False)
    details = Column(Text, nullable=True)
    status = Column(Enum(DisputeStatus), default=DisputeStatus.open, nullable=False)
    resolution = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    receipt = relationship("InteractionReceipt", back_populates="disputes")
    raised_by = relationship("Agent", foreign_keys=[raised_by_agent_id])


# ---------------------------------------------------------------------------
# AgentRiskSignal
# ---------------------------------------------------------------------------

class AgentRiskSignal(Base):
    __tablename__ = "agent_risk_signals"

    id = Column(String, primary_key=True, default=_uuid)
    agent_id = Column(String, ForeignKey("agents.id"), nullable=False, index=True)
    signal_type = Column(Enum(RiskSignalType), nullable=False)
    score = Column(Float, nullable=False)
    evidence = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    agent = relationship("Agent", back_populates="risk_signals")
