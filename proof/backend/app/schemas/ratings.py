from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_validator


VALID_DIMENSIONS = {"reliability", "accuracy_quality", "latency_responsiveness", "cost_integrity", "protocol_hygiene"}


class RatingDimensions(BaseModel):
    reliability: Optional[float] = Field(default=None, ge=1, le=5)
    accuracy_quality: Optional[float] = Field(default=None, ge=1, le=5)
    latency_responsiveness: Optional[float] = Field(default=None, ge=1, le=5)
    cost_integrity: Optional[float] = Field(default=None, ge=1, le=5)
    protocol_hygiene: Optional[float] = Field(default=None, ge=1, le=5)

    def to_dict(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if v is not None}

    @field_validator("*", mode="before")
    @classmethod
    def check_at_least_one(cls, v):
        return v


class SubmitRatingRequest(BaseModel):
    receipt_id: str = Field(..., description="Receipt that proves the interaction")
    rated_agent_id: str = Field(..., description="Agent being rated")
    dimensions: RatingDimensions
    comment: Optional[str] = Field(default=None, max_length=1000)

    model_config = {"json_schema_extra": {
        "example": {
            "receipt_id": "receipt-uuid",
            "rated_agent_id": "agent-uuid",
            "dimensions": {"reliability": 4, "latency_responsiveness": 5},
            "comment": "Delivered on time with accurate results.",
        }
    }}


class RatingResponse(BaseModel):
    rating_id: str
    rater_agent_id: str
    rated_agent_id: str
    receipt_id: str
    dimensions: dict
    overall: Optional[float]
    comment: Optional[str]
    created_at: datetime
    status: str

    model_config = {"from_attributes": True}


class TrustScoreResponse(BaseModel):
    agent_id: str
    trust_score: float
    rating_count: int
    unilateral_count: int
    bilateral_count: int
    platform_verified_count: int
    verified_pct: float
    dispute_rate: float
    receipt_count: int
    updated_at: Optional[datetime]
