"""
Dispute endpoints.
"""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_agent, get_admin
from app.db.models import Agent, InteractionReceipt, Dispute, DisputeStatus, DisputeReasonCode
from app.schemas.disputes import SubmitDisputeRequest, DisputeResponse, ResolveDisputeRequest

router = APIRouter(prefix="/disputes", tags=["Disputes"])


@router.post("", response_model=DisputeResponse, status_code=201)
def submit_dispute(
    body: SubmitDisputeRequest,
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
):
    """
    Submit a dispute for a receipt.
    Only parties to the receipt can raise a dispute.
    """
    receipt = db.query(InteractionReceipt).filter(
        InteractionReceipt.id == body.receipt_id
    ).first()
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")

    # Only involved parties can dispute
    if current_agent.id not in (receipt.issuer_agent_id, receipt.counterparty_agent_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only parties to the receipt can raise a dispute",
        )

    # Validate reason code
    try:
        reason = DisputeReasonCode(body.reason_code)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid reason_code. Valid values: {[e.value for e in DisputeReasonCode]}",
        )

    dispute = Dispute(
        receipt_id=body.receipt_id,
        raised_by_agent_id=current_agent.id,
        reason_code=reason,
        details=body.details,
    )
    db.add(dispute)
    db.commit()
    db.refresh(dispute)

    return _to_response(dispute)


@router.get("/{dispute_id}", response_model=DisputeResponse)
def get_dispute(
    dispute_id: str,
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
):
    """Get dispute details (must be a party or admin)."""
    dispute = db.query(Dispute).filter(Dispute.id == dispute_id).first()
    if not dispute:
        raise HTTPException(status_code=404, detail="Dispute not found")

    receipt = db.query(InteractionReceipt).filter(
        InteractionReceipt.id == dispute.receipt_id
    ).first()
    if current_agent.id not in (receipt.issuer_agent_id, receipt.counterparty_agent_id):
        raise HTTPException(status_code=403, detail="Access denied")

    return _to_response(dispute)


@router.post("/{dispute_id}/resolve", dependencies=[Depends(get_admin)], response_model=DisputeResponse)
def resolve_dispute(
    dispute_id: str,
    body: ResolveDisputeRequest,
    db: Session = Depends(get_db),
):
    """Admin: resolve or reject a dispute."""
    dispute = db.query(Dispute).filter(Dispute.id == dispute_id).first()
    if not dispute:
        raise HTTPException(status_code=404, detail="Dispute not found")

    if body.status not in ("resolved", "rejected"):
        raise HTTPException(status_code=400, detail="status must be 'resolved' or 'rejected'")

    dispute.status = DisputeStatus(body.status)
    dispute.resolution = body.resolution
    dispute.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(dispute)
    return _to_response(dispute)


@router.get("", dependencies=[Depends(get_admin)], response_model=list[DisputeResponse])
def list_disputes(
    status_filter: str = "open",
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
):
    """Admin: list disputes by status."""
    try:
        ds = DisputeStatus(status_filter)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid status filter")

    disputes = (
        db.query(Dispute)
        .filter(Dispute.status == ds)
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return [_to_response(d) for d in disputes]


def _to_response(d: Dispute) -> DisputeResponse:
    return DisputeResponse(
        dispute_id=d.id,
        receipt_id=d.receipt_id,
        raised_by_agent_id=d.raised_by_agent_id,
        reason_code=d.reason_code.value,
        details=d.details,
        status=d.status.value,
        resolution=d.resolution,
        created_at=d.created_at,
        updated_at=d.updated_at,
    )
