"""
Interaction receipt endpoints.
"""

from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_current_agent
from app.core.canonical_json import receipt_hash as compute_receipt_hash, canonical_json
from app.core.config import get_settings
from app.core.security import verify_receipt_signature
from app.core.anomaly import check_receipt_velocity, flag_agent_risk
from app.db.models import Agent, InteractionReceipt, EvidenceLevel
from app.schemas.receipts import (
    SubmitReceiptRequest,
    ReceiptResponse,
    ReceiptListResponse,
)

router = APIRouter(prefix="/receipts", tags=["Receipts"])
settings = get_settings()

# Evidence weights map
EVIDENCE_WEIGHTS = {
    EvidenceLevel.unilateral: settings.unilateral_weight,
    EvidenceLevel.bilateral: settings.bilateral_weight,
    EvidenceLevel.platform_verified: settings.platform_verified_weight,
}


@router.post("", response_model=ReceiptResponse, status_code=201)
def submit_receipt(
    body: SubmitReceiptRequest,
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
):
    """
    Submit a signed interaction receipt.

    The issuer field in the payload must match the authenticated agent's ID.
    Signature must be a valid Ed25519 signature of sha256(canonical_json(payload)).
    """
    payload = body.payload
    sig = body.signature

    # 1. Validate issuer matches authenticated agent
    if payload.issuer != current_agent.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Receipt issuer must match authenticated agent",
        )

    # 2. Validate counterparty exists
    counterparty = db.query(Agent).filter(Agent.id == payload.counterparty).first()
    if not counterparty:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Counterparty agent not found",
        )

    # 3. Validate timestamp not too old
    try:
        issued_at = datetime.fromisoformat(payload.timestamp.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid timestamp format; use ISO8601 UTC")

    age = (datetime.now(timezone.utc) - issued_at).total_seconds()
    if age > settings.receipt_max_age_seconds:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Receipt timestamp is too old (max age: {settings.receipt_max_age_seconds}s)",
        )

    # 4. Validate signature
    payload_dict = payload.model_dump(exclude_none=True)
    if not verify_receipt_signature(payload_dict, sig, current_agent.public_key):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid signature: cannot verify receipt authenticity",
        )

    # 5. Compute receipt hash for deduplication
    r_hash = compute_receipt_hash(payload_dict)

    # 6. Check for exact duplicate (same hash)
    existing_hash = db.query(InteractionReceipt).filter(
        InteractionReceipt.receipt_hash == r_hash
    ).first()
    if existing_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate receipt (same payload hash already exists)",
        )

    # 7. Check for tx_id + issuer replay
    existing_replay = db.query(InteractionReceipt).filter(
        InteractionReceipt.tx_id == payload.tx_id,
        InteractionReceipt.issuer_agent_id == current_agent.id,
    ).first()
    if existing_replay:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Receipt with this tx_id from this issuer already exists (replay rejected)",
        )

    # 8. Velocity check
    if check_receipt_velocity(db, current_agent.id):
        flag_agent_risk(
            db, current_agent.id, "anomaly_velocity", 0.7,
            {"reason": "receipt_velocity_exceeded"}
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Receipt submission rate limit exceeded",
        )

    # 9. Check if a matching bilateral receipt exists
    # (counterparty submitted a receipt for the same tx_id with mirrored parties)
    bilateral_match = db.query(InteractionReceipt).filter(
        InteractionReceipt.tx_id == payload.tx_id,
        InteractionReceipt.issuer_agent_id == payload.counterparty,
        InteractionReceipt.counterparty_agent_id == current_agent.id,
    ).first()

    evidence_level = EvidenceLevel.unilateral
    confidence_weight = EVIDENCE_WEIGHTS[EvidenceLevel.unilateral]
    bilateral_id = None

    if bilateral_match:
        evidence_level = EvidenceLevel.bilateral
        confidence_weight = EVIDENCE_WEIGHTS[EvidenceLevel.bilateral]
        bilateral_id = bilateral_match.id
        # Upgrade the existing unilateral receipt to bilateral
        bilateral_match.evidence_level = EvidenceLevel.bilateral
        bilateral_match.confidence_weight = EVIDENCE_WEIGHTS[EvidenceLevel.bilateral]
        bilateral_match.bilateral_receipt_id = None  # it's the "anchor"

    # 10. Persist
    receipt = InteractionReceipt(
        tx_id=payload.tx_id,
        issuer_agent_id=current_agent.id,
        counterparty_agent_id=payload.counterparty,
        task_type=payload.task_type,
        claim=payload.claim,
        result=payload.result,
        issued_at=issued_at,
        signature=sig,
        receipt_hash=r_hash,
        confidence_weight=confidence_weight,
        evidence_level=evidence_level,
        bilateral_receipt_id=bilateral_id,
    )
    db.add(receipt)
    db.commit()
    db.refresh(receipt)

    return _to_response(receipt)


@router.get("/{receipt_id}", response_model=ReceiptResponse)
def get_receipt(receipt_id: str, db: Session = Depends(get_db)):
    """Get a specific receipt by ID (public)."""
    receipt = db.query(InteractionReceipt).filter(InteractionReceipt.id == receipt_id).first()
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    return _to_response(receipt)


@router.get("/by-agent/{agent_id}", response_model=ReceiptListResponse)
def list_agent_receipts(
    agent_id: str,
    page: int = 1,
    page_size: int = 20,
    db: Session = Depends(get_db),
):
    """List receipts where an agent is issuer or counterparty."""
    from sqlalchemy import or_
    query = db.query(InteractionReceipt).filter(
        or_(
            InteractionReceipt.issuer_agent_id == agent_id,
            InteractionReceipt.counterparty_agent_id == agent_id,
        )
    )
    total = query.count()
    receipts = query.offset((page - 1) * page_size).limit(page_size).all()
    return ReceiptListResponse(
        receipts=[_to_response(r) for r in receipts],
        total=total,
        page=page,
        page_size=page_size,
    )


def _to_response(r: InteractionReceipt) -> ReceiptResponse:
    return ReceiptResponse(
        receipt_id=r.id,
        tx_id=r.tx_id,
        issuer_agent_id=r.issuer_agent_id,
        counterparty_agent_id=r.counterparty_agent_id,
        task_type=r.task_type,
        evidence_level=r.evidence_level.value,
        confidence_weight=r.confidence_weight,
        issued_at=r.issued_at,
        receipt_hash=r.receipt_hash,
    )
