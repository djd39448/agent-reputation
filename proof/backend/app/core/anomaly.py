"""
Anomaly detection: velocity thresholds, collusion detection, sybil signals.
Lightweight MVP implementation — flags agents for manual review.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy.orm import Session

# These are imported lazily inside functions to avoid circular imports


def check_receipt_velocity(
    db: Session,
    agent_id: str,
    window_hours: int = 1,
    threshold: int = 50,
) -> bool:
    """
    Return True if agent has submitted too many receipts recently.
    """
    from app.db.models import InteractionReceipt

    cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    count = (
        db.query(InteractionReceipt)
        .filter(
            InteractionReceipt.issuer_agent_id == agent_id,
            InteractionReceipt.issued_at >= cutoff,
        )
        .count()
    )
    return count >= threshold


def check_rating_velocity(
    db: Session,
    agent_id: str,
    window_hours: int = 1,
    threshold: int = 20,
) -> bool:
    """
    Return True if agent has submitted too many ratings recently.
    """
    from app.db.models import Rating

    cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    count = (
        db.query(Rating)
        .filter(
            Rating.rater_agent_id == agent_id,
            Rating.created_at >= cutoff,
        )
        .count()
    )
    return count >= threshold


def flag_agent_risk(
    db: Session,
    agent_id: str,
    signal_type: str,
    score: float,
    evidence: dict,
) -> None:
    """Record a risk signal for an agent."""
    from app.db.models import AgentRiskSignal

    signal = AgentRiskSignal(
        agent_id=agent_id,
        signal_type=signal_type,
        score=score,
        evidence=evidence,
    )
    db.add(signal)
    db.commit()


def detect_collusion_ring(
    db: Session,
    agent_id: str,
    lookback_days: int = 30,
    min_mutual_ratings: int = 3,
) -> Optional[list[str]]:
    """
    Simple collusion detection: find agents that have mutually rated each other
    more than min_mutual_ratings times in the lookback window.

    Returns list of suspected colluding agent IDs, or None.
    """
    from app.db.models import Rating, InteractionReceipt

    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)

    # Agents this agent has rated
    outgoing = (
        db.query(Rating.rated_agent_id)
        .filter(Rating.rater_agent_id == agent_id, Rating.created_at >= cutoff)
        .all()
    )
    outgoing_ids = {row[0] for row in outgoing}

    if not outgoing_ids:
        return None

    # Among those, find who has also rated this agent
    mutual_raters = (
        db.query(Rating.rater_agent_id)
        .filter(
            Rating.rater_agent_id.in_(outgoing_ids),
            Rating.rated_agent_id == agent_id,
            Rating.created_at >= cutoff,
        )
        .all()
    )
    mutual_ids = [row[0] for row in mutual_raters]

    if len(mutual_ids) >= min_mutual_ratings:
        return mutual_ids

    return None
