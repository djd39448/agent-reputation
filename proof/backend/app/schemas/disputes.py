from datetime import datetime
from typing import Optional, Any
from pydantic import BaseModel, Field


class SubmitDisputeRequest(BaseModel):
    receipt_id: str
    reason_code: str = Field(..., description="not_me | forged | incomplete | performance_dispute")
    details: Optional[str] = Field(default=None, max_length=5000)

    model_config = {"json_schema_extra": {
        "example": {
            "receipt_id": "receipt-uuid",
            "reason_code": "performance_dispute",
            "details": "The agent did not complete the task as agreed.",
        }
    }}


class DisputeResponse(BaseModel):
    dispute_id: str
    receipt_id: str
    raised_by_agent_id: str
    reason_code: str
    details: Optional[str]
    status: str
    resolution: Optional[dict[str, Any]]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ResolveDisputeRequest(BaseModel):
    status: str = Field(..., description="resolved | rejected")
    resolution: Optional[dict[str, Any]] = None
