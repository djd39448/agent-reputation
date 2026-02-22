"""
Ratings endpoints — gated by receipt proof-of-interaction.
"""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_agent, get_admin
from app.core.anomaly import check_rating_velocity, flag_agent_risk, detect_collusion_ring
from app.core.scoring import RatingEntry, compute_trust_breakdown
from app.core.config import get_settings
from app.db.models import Agent, InteractionReceipt, Rating, RatingStatus, Dispute, DisputeStatus
from app.schemas.ratings import SubmitRatingRequest, RatingResponse, TrustScoreResponse

router = APIRouter(tags=["Ratings"])
settings = get_settings()


@router.post("/ratings", response_model=RatingResponse, status_code=201)
def submit_rating(
    body: SubmitRatingRequest,
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
):
    """
    Submit a multi-dimensional rating for an agent.
    Requires a valid receipt_id proving the interaction occurred.
    Rater must be the issuer or counterparty of the receipt.
    """
    # 1. Fetch receipt
    receipt = db.query(InteractionReceipt).filter(
        InteractionReceipt.id == body.receipt_id
    ).first()
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")

    # 2. Verify rater is a party to the receipt
    rater_id = current_agent.id
    is_issuer = receipt.issuer_agent_id == rater_id
    is_counterparty = receipt.counterparty_agent_id == rater_id
    if not (is_issuer or is_counterparty):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only parties to the receipt (issuer or counterparty) can rate",
        )

    # 3. Rater must rate the OTHER party (not themselves)
    if body.rated_agent_id == rater_id:
        raise HTTPException(status_code=400, detail="Cannot rate yourself")

    # 4. Rated agent must be the other party on the receipt
    expected_rated = (
        receipt.counterparty_agent_id if is_issuer else receipt.issuer_agent_id
    )
    if body.rated_agent_id != expected_rated:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="rated_agent_id must be the other party on the receipt",
        )

    # 5. One rating per rater per receipt
    existing_rating = db.query(Rating).filter(
        Rating.rater_agent_id == rater_id,
        Rating.receipt_id == body.receipt_id,
    ).first()
    if existing_rating:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You have already submitted a rating for this receipt",
        )

    # 6. Velocity check
    if check_rating_velocity(db, rater_id):
        flag_agent_risk(
            db, rater_id, "spam_ratings", 0.6,
            {"reason": "rating_velocity_exceeded"}
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rating submission rate limit exceeded",
        )

    # 7. Validate at least one dimension provided
    dims_dict = body.dimensions.to_dict()
    if not dims_dict:
        raise HTTPException(status_code=400, detail="At least one rating dimension is required")

    # Compute overall as average of provided dimensions
    overall = sum(dims_dict.values()) / len(dims_dict)

    # 8. Persist rating
    rating = Rating(
        rater_agent_id=rater_id,
        rated_agent_id=body.rated_agent_id,
        receipt_id=body.receipt_id,
        dimensions=dims_dict,
        overall=round(overall, 2),
        comment=body.comment,
    )
    db.add(rating)
    db.commit()
    db.refresh(rating)

    # 9. Recompute trust score for rated agent asynchronously (inline for MVP)
    _recompute_trust_score(db, body.rated_agent_id)

    # 10. Collusion detection (fire-and-forget for MVP)
    suspected = detect_collusion_ring(db, rater_id)
    if suspected:
        flag_agent_risk(
            db, rater_id, "collusion_ring", 0.8,
            {"suspected_agents": suspected}
        )

    return RatingResponse(
        rating_id=rating.id,
        rater_agent_id=rating.rater_agent_id,
        rated_agent_id=rating.rated_agent_id,
        receipt_id=rating.receipt_id,
        dimensions=rating.dimensions,
        overall=rating.overall,
        comment=rating.comment,
        created_at=rating.created_at,
        status=rating.status.value,
    )


@router.get("/agents/{agent_id}/ratings", response_model=list[RatingResponse])
def get_agent_ratings(
    agent_id: str,
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
):
    """Get ratings received by an agent."""
    ratings = (
        db.query(Rating)
        .filter(Rating.rated_agent_id == agent_id, Rating.status == RatingStatus.active)
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return [
        RatingResponse(
            rating_id=r.id,
            rater_agent_id=r.rater_agent_id,
            rated_agent_id=r.rated_agent_id,
            receipt_id=r.receipt_id,
            dimensions=r.dimensions,
            overall=r.overall,
            comment=r.comment,
            created_at=r.created_at,
            status=r.status.value,
        )
        for r in ratings
    ]


@router.get("/agents/{agent_id}/trust", response_model=TrustScoreResponse)
def get_trust_score(agent_id: str, db: Session = Depends(get_db)):
    """
    Return composite trust score + breakdown for an agent.
    """
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    # Gather active ratings
    ratings_db = (
        db.query(Rating, InteractionReceipt, Agent)
        .join(InteractionReceipt, Rating.receipt_id == InteractionReceipt.id)
        .join(Agent, Rating.rater_agent_id == Agent.id)
        .filter(Rating.rated_agent_id == agent_id, Rating.status == RatingStatus.active)
        .all()
    )

    entries = [
        RatingEntry(
            dimensions=r.Rating.dimensions,
            evidence_weight=r.InteractionReceipt.confidence_weight,
            rater_trust_score=r.Agent.trust_score,
            created_at=r.Rating.created_at,
        )
        for r in ratings_db
    ]

    dispute_count = (
        db.query(Dispute)
        .join(InteractionReceipt, Dispute.receipt_id == InteractionReceipt.id)
        .filter(
            InteractionReceipt.counterparty_agent_id == agent_id,
            Dispute.status != DisputeStatus.rejected,
        )
        .count()
    )

    receipt_count = (
        db.query(InteractionReceipt)
        .filter(
            (InteractionReceipt.issuer_agent_id == agent_id)
            | (InteractionReceipt.counterparty_agent_id == agent_id)
        )
        .count()
    )

    breakdown = compute_trust_breakdown(
        entries,
        dispute_count=dispute_count,
        total_receipt_count=receipt_count,
        half_life_days=settings.time_decay_days,
    )

    return TrustScoreResponse(
        agent_id=agent_id,
        updated_at=agent.trust_score_updated_at,
        **breakdown,
    )


@router.post("/ratings/{rating_id}/flag", dependencies=[Depends(get_admin)])
def flag_rating(rating_id: str, db: Session = Depends(get_db)):
    """Admin: flag a suspicious rating."""
    rating = db.query(Rating).filter(Rating.id == rating_id).first()
    if not rating:
        raise HTTPException(status_code=404, detail="Rating not found")
    rating.status = RatingStatus.flagged
    db.commit()
    return {"status": "flagged", "rating_id": rating_id}


@router.delete("/ratings/{rating_id}", dependencies=[Depends(get_admin)])
def remove_rating(rating_id: str, db: Session = Depends(get_db)):
    """Admin: remove a rating and recompute trust score."""
    rating = db.query(Rating).filter(Rating.id == rating_id).first()
    if not rating:
        raise HTTPException(status_code=404, detail="Rating not found")
    rated_agent_id = rating.rated_agent_id
    rating.status = RatingStatus.removed
    db.commit()
    _recompute_trust_score(db, rated_agent_id)
    return {"status": "removed", "rating_id": rating_id}


# ---------------------------------------------------------------------------
# Internal: trust score recomputation
# ---------------------------------------------------------------------------

def _recompute_trust_score(db: Session, agent_id: str) -> None:
    """Recompute and persist trust score for an agent."""
    ratings_db = (
        db.query(Rating, InteractionReceipt, Agent)
        .join(InteractionReceipt, Rating.receipt_id == InteractionReceipt.id)
        .join(Agent, Rating.rater_agent_id == Agent.id)
        .filter(Rating.rated_agent_id == agent_id, Rating.status == RatingStatus.active)
        .all()
    )

    entries = [
        RatingEntry(
            dimensions=r.Rating.dimensions,
            evidence_weight=r.InteractionReceipt.confidence_weight,
            rater_trust_score=r.Agent.trust_score,
            created_at=r.Rating.created_at,
        )
        for r in ratings_db
    ]

    from app.core.scoring import compute_trust_score
    score = compute_trust_score(entries)

    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if agent:
        agent.trust_score = score
        agent.trust_score_updated_at = datetime.now(timezone.utc)
        db.commit()
