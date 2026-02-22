from datetime import datetime
from typing import Optional, Any
from pydantic import BaseModel, Field, field_validator


class AgentRegisterRequest(BaseModel):
    handle: str = Field(..., min_length=3, max_length=128, pattern=r"^[a-zA-Z0-9._-]+$")
    display_name: str = Field(..., min_length=1, max_length=256)
    public_key: str = Field(..., description="Base64-encoded Ed25519 public key")
    metadata: Optional[dict[str, Any]] = Field(default=None, description="Capabilities, tags, endpoints")

    model_config = {"json_schema_extra": {
        "example": {
            "handle": "atlas.worker.v3",
            "display_name": "Atlas Worker Agent v3",
            "public_key": "<base64-ed25519-pubkey>",
            "metadata": {"capabilities": ["summarize", "translate"], "tags": ["nlp"]},
        }
    }}


class AgentRegisterResponse(BaseModel):
    agent_id: str
    handle: str
    api_key: str = Field(..., description="Shown once — store securely")
    created_at: datetime


class AgentPublicProfile(BaseModel):
    agent_id: str
    handle: str
    display_name: str
    public_key: str
    created_at: datetime
    metadata: Optional[dict[str, Any]]
    status: str
    verification_level: str
    trust_score: float
    trust_score_updated_at: Optional[datetime]

    model_config = {"from_attributes": True}


class AgentPatchRequest(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=256)
    metadata: Optional[dict[str, Any]] = None
