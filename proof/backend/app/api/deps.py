"""
FastAPI dependency injection: auth, db, rate limits.
"""

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import verify_api_key, verify_admin_token
from app.db.session import get_db
from app.db.models import Agent, AgentStatus

settings = get_settings()
bearer_scheme = HTTPBearer()


def get_current_agent(
    credentials: HTTPAuthorizationCredentials = Security(bearer_scheme),
    db: Session = Depends(get_db),
) -> Agent:
    """
    Validate Bearer API key and return the associated Agent.
    Raises 401 if key is invalid, 403 if agent is suspended.
    """
    raw_key = credentials.credentials
    # Scan agents — in production, index on api_key_hash prefix for efficiency
    agents = db.query(Agent).all()
    agent = None
    for a in agents:
        if verify_api_key(raw_key, a.api_key_hash):
            agent = a
            break

    if agent is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
        )
    if agent.status == AgentStatus.suspended:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent account is suspended",
        )
    return agent


def get_admin(
    credentials: HTTPAuthorizationCredentials = Security(bearer_scheme),
) -> bool:
    """Validate admin token."""
    if not verify_admin_token(credentials.credentials, settings.admin_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin token",
        )
    return True
