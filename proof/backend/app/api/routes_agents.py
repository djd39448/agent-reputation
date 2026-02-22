"""
Agent registration and profile endpoints.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from datetime import datetime, timezone

from app.api.deps import get_db, get_current_agent, get_admin
from app.core.security import generate_api_key
from app.db.models import Agent, AgentStatus
from app.schemas.agents import (
    AgentRegisterRequest,
    AgentRegisterResponse,
    AgentPublicProfile,
    AgentPatchRequest,
)

router = APIRouter(prefix="/agents", tags=["Agents"])


@router.post("/register", response_model=AgentRegisterResponse, status_code=201)
def register_agent(
    body: AgentRegisterRequest,
    db: Session = Depends(get_db),
):
    """
    Register a new agent with an Ed25519 public key.
    Returns the agent_id and API key (shown once — store it securely).
    """
    # Check handle uniqueness
    existing = db.query(Agent).filter(Agent.handle == body.handle).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Handle '{body.handle}' is already taken",
        )

    raw_key, hashed_key = generate_api_key()

    agent = Agent(
        handle=body.handle,
        display_name=body.display_name,
        public_key=body.public_key,
        api_key_hash=hashed_key,
        metadata_=body.metadata,
    )
    db.add(agent)
    db.commit()
    db.refresh(agent)

    return AgentRegisterResponse(
        agent_id=agent.id,
        handle=agent.handle,
        api_key=raw_key,
        created_at=agent.created_at,
    )


@router.get("/{agent_id}", response_model=AgentPublicProfile)
def get_agent(agent_id: str, db: Session = Depends(get_db)):
    """Get public profile for an agent by ID."""
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return _to_profile(agent)


@router.get("/by-handle/{handle}", response_model=AgentPublicProfile)
def get_agent_by_handle(handle: str, db: Session = Depends(get_db)):
    """Get public profile for an agent by handle."""
    agent = db.query(Agent).filter(Agent.handle == handle).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return _to_profile(agent)


@router.patch("/{agent_id}", response_model=AgentPublicProfile)
def patch_agent(
    agent_id: str,
    body: AgentPatchRequest,
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
):
    """Update agent profile (authenticated — must be the agent itself)."""
    if current_agent.id != agent_id:
        raise HTTPException(status_code=403, detail="Cannot modify another agent's profile")

    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    if body.display_name is not None:
        agent.display_name = body.display_name
    if body.metadata is not None:
        agent.metadata_ = body.metadata

    db.commit()
    db.refresh(agent)
    return _to_profile(agent)


# ---------------------------------------------------------------------------
# Admin: suspend / reinstate
# ---------------------------------------------------------------------------

@router.post("/{agent_id}/suspend", dependencies=[Depends(get_admin)])
def suspend_agent(agent_id: str, db: Session = Depends(get_db)):
    """Admin: suspend an agent."""
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    agent.status = AgentStatus.suspended
    db.commit()
    return {"status": "suspended", "agent_id": agent_id}


@router.post("/{agent_id}/reinstate", dependencies=[Depends(get_admin)])
def reinstate_agent(agent_id: str, db: Session = Depends(get_db)):
    """Admin: reinstate a suspended agent."""
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    agent.status = AgentStatus.active
    db.commit()
    return {"status": "active", "agent_id": agent_id}


# ---------------------------------------------------------------------------
# Admin: list all agents
# ---------------------------------------------------------------------------

@router.get("", response_model=list[AgentPublicProfile], dependencies=[Depends(get_admin)])
def list_agents(
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
):
    """Admin: list all registered agents."""
    offset = (page - 1) * page_size
    agents = db.query(Agent).offset(offset).limit(page_size).all()
    return [_to_profile(a) for a in agents]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_profile(agent: Agent) -> AgentPublicProfile:
    return AgentPublicProfile(
        agent_id=agent.id,
        handle=agent.handle,
        display_name=agent.display_name,
        public_key=agent.public_key,
        created_at=agent.created_at,
        metadata=agent.metadata_,
        status=agent.status.value,
        verification_level=agent.verification_level.value,
        trust_score=agent.trust_score,
        trust_score_updated_at=agent.trust_score_updated_at,
    )
