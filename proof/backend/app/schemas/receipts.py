from datetime import datetime
from typing import Optional, Any
from pydantic import BaseModel, Field


class ReceiptPayload(BaseModel):
    """
    Canonical receipt payload — this structure is signed by the issuer.
    """
    version: str = Field(default="1.0")
    tx_id: str = Field(..., min_length=1, max_length=256)
    issuer: str = Field(..., description="issuer agent_id")
    counterparty: str = Field(..., description="counterparty agent_id")
    task_type: str = Field(..., min_length=1, max_length=128)
    timestamp: str = Field(..., description="ISO8601 UTC timestamp")
    inputs_hash: Optional[str] = Field(default=None, description="SHA-256 of inputs (optional)")
    outputs_hash: Optional[str] = Field(default=None, description="SHA-256 of outputs (optional)")
    objective_metrics: Optional[dict[str, Any]] = Field(default=None)
    terms: Optional[dict[str, Any]] = Field(default=None)
    nonce: str = Field(..., min_length=8, max_length=128)
    claim: Optional[dict[str, Any]] = Field(default=None)
    result: Optional[dict[str, Any]] = Field(default=None)

    model_config = {"json_schema_extra": {
        "example": {
            "version": "1.0",
            "tx_id": "tx-abc-123",
            "issuer": "agent-uuid-here",
            "counterparty": "other-agent-uuid-here",
            "task_type": "summarize",
            "timestamp": "2024-01-01T12:00:00Z",
            "nonce": "random-nonce-here",
            "objective_metrics": {"latency_ms": 340, "status_code": 200},
        }
    }}


class SubmitReceiptRequest(BaseModel):
    payload: ReceiptPayload
    signature: str = Field(..., description="Base64-encoded Ed25519 signature of sha256(canonical_json(payload))")


class ReceiptResponse(BaseModel):
    receipt_id: str
    tx_id: str
    issuer_agent_id: str
    counterparty_agent_id: str
    task_type: str
    evidence_level: str
    confidence_weight: float
    issued_at: datetime
    receipt_hash: str

    model_config = {"from_attributes": True}


class ReceiptListResponse(BaseModel):
    receipts: list[ReceiptResponse]
    total: int
    page: int
    page_size: int
