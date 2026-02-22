"""Initial schema: agents, receipts, ratings, disputes, risk signals

Revision ID: 0001
Revises:
Create Date: 2024-01-01 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enums
    agent_status = postgresql.ENUM("active", "suspended", name="agentstatus")
    verification_level = postgresql.ENUM("none", "verified_kyc", "verified_escrow", name="verificationlevel")
    evidence_level = postgresql.ENUM("unilateral", "bilateral", "platform_verified", name="evidencelevel")
    rating_status = postgresql.ENUM("active", "flagged", "removed", name="ratingstatus")
    dispute_status = postgresql.ENUM("open", "resolved", "rejected", name="disputestatus")
    dispute_reason = postgresql.ENUM("not_me", "forged", "incomplete", "performance_dispute", name="disputereasoncode")
    risk_signal_type = postgresql.ENUM("sybil_cluster", "collusion_ring", "spam_ratings", "anomaly_velocity", name="risksignaltype")

    for enum in [agent_status, verification_level, evidence_level, rating_status, dispute_status, dispute_reason, risk_signal_type]:
        enum.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "agents",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("handle", sa.String(128), nullable=False),
        sa.Column("display_name", sa.String(256), nullable=False),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column("api_key_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metadata", postgresql.JSONB(), nullable=True),
        sa.Column("status", sa.Enum("active", "suspended", name="agentstatus", create_type=False), nullable=False, server_default="active"),
        sa.Column("verification_level", sa.Enum("none", "verified_kyc", "verified_escrow", name="verificationlevel", create_type=False), nullable=False, server_default="none"),
        sa.Column("trust_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("trust_score_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agents_handle", "agents", ["handle"], unique=True)

    op.create_table(
        "interaction_receipts",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("tx_id", sa.String(256), nullable=False),
        sa.Column("issuer_agent_id", sa.String(), nullable=False),
        sa.Column("counterparty_agent_id", sa.String(), nullable=False),
        sa.Column("task_type", sa.String(128), nullable=False),
        sa.Column("claim", postgresql.JSONB(), nullable=True),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        sa.Column("receipt_hash", sa.String(64), nullable=False),
        sa.Column("confidence_weight", sa.Float(), nullable=False, server_default="0.35"),
        sa.Column("evidence_level", sa.Enum("unilateral", "bilateral", "platform_verified", name="evidencelevel", create_type=False), nullable=False, server_default="unilateral"),
        sa.Column("bilateral_receipt_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["issuer_agent_id"], ["agents.id"]),
        sa.ForeignKeyConstraint(["counterparty_agent_id"], ["agents.id"]),
        sa.ForeignKeyConstraint(["bilateral_receipt_id"], ["interaction_receipts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tx_id", "issuer_agent_id", name="uq_receipt_tx_issuer"),
    )
    op.create_index("ix_receipts_tx_id", "interaction_receipts", ["tx_id"])
    op.create_index("ix_receipts_issuer", "interaction_receipts", ["issuer_agent_id"])
    op.create_index("ix_receipts_counterparty", "interaction_receipts", ["counterparty_agent_id"])
    op.create_index("ix_receipts_hash", "interaction_receipts", ["receipt_hash"], unique=True)
    op.create_index("ix_receipts_task_type", "interaction_receipts", ["task_type"])
    op.create_index("ix_receipts_counterparty_task", "interaction_receipts", ["counterparty_agent_id", "task_type"])

    op.create_table(
        "ratings",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("rater_agent_id", sa.String(), nullable=False),
        sa.Column("rated_agent_id", sa.String(), nullable=False),
        sa.Column("receipt_id", sa.String(), nullable=False),
        sa.Column("dimensions", postgresql.JSONB(), nullable=False),
        sa.Column("overall", sa.Float(), nullable=True),
        sa.Column("comment", sa.String(1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.Enum("active", "flagged", "removed", name="ratingstatus", create_type=False), nullable=False, server_default="active"),
        sa.ForeignKeyConstraint(["rater_agent_id"], ["agents.id"]),
        sa.ForeignKeyConstraint(["rated_agent_id"], ["agents.id"]),
        sa.ForeignKeyConstraint(["receipt_id"], ["interaction_receipts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("rater_agent_id", "receipt_id", name="uq_rating_rater_receipt"),
    )
    op.create_index("ix_ratings_rater", "ratings", ["rater_agent_id"])
    op.create_index("ix_ratings_rated", "ratings", ["rated_agent_id"])
    op.create_index("ix_ratings_receipt", "ratings", ["receipt_id"])

    op.create_table(
        "disputes",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("receipt_id", sa.String(), nullable=False),
        sa.Column("raised_by_agent_id", sa.String(), nullable=False),
        sa.Column("reason_code", sa.Enum("not_me", "forged", "incomplete", "performance_dispute", name="disputereasoncode", create_type=False), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("status", sa.Enum("open", "resolved", "rejected", name="disputestatus", create_type=False), nullable=False, server_default="open"),
        sa.Column("resolution", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["receipt_id"], ["interaction_receipts.id"]),
        sa.ForeignKeyConstraint(["raised_by_agent_id"], ["agents.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_disputes_receipt", "disputes", ["receipt_id"])

    op.create_table(
        "agent_risk_signals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("signal_type", sa.Enum("sybil_cluster", "collusion_ring", "spam_ratings", "anomaly_velocity", name="risksignaltype", create_type=False), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_risk_signals_agent", "agent_risk_signals", ["agent_id"])


def downgrade() -> None:
    op.drop_table("agent_risk_signals")
    op.drop_table("disputes")
    op.drop_table("ratings")
    op.drop_table("interaction_receipts")
    op.drop_table("agents")

    for enum_name in ["agentstatus", "verificationlevel", "evidencelevel", "ratingstatus", "disputestatus", "disputereasoncode", "risksignaltype"]:
        op.execute(f"DROP TYPE IF EXISTS {enum_name}")
