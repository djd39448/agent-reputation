"""
Discovery endpoint — agent-shoppable search.
"""

from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, cast, String
from sqlalchemy.dialects.postgresql import JSONB

from app.api.deps import get_db
from app.db.models import Agent, AgentStatus

router = APIRouter(prefix="/discover", tags=["Discover"])


class DiscoverResult:
    def __init__(self, agent: Agent):
        self.agent_id = agent.id
        self.handle = agent.handle
        self.display_name = agent.display_name
        self.trust_score = agent.trust_score
        self.verification_level = agent.verification_level.value
        self.metadata = agent.metadata_
        self.trust_score_updated_at = agent.trust_score_updated_at


@router.get("")
def discover_agents(
    task_type: Optional[str] = Query(default=None, description="Filter by capability/task type in metadata tags"),
    tags: Optional[str] = Query(default=None, description="Comma-separated tags"),
    min_trust: Optional[float] = Query(default=None, ge=0.0, le=1.0),
    evidence_preference: Optional[str] = Query(default=None, description="unilateral | bilateral | platform_verified"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """
    Discover agents by capability and rank by trust score.

    Filters:
    - task_type: match against metadata.capabilities list
    - tags: comma-separated, match against metadata.tags
    - min_trust: minimum trust_score threshold
    - evidence_preference: only show agents with receipts at this level or above

    Returns ranked list with trust details and confidence indicators.
    """
    query = db.query(Agent).filter(Agent.status == AgentStatus.active)

    if min_trust is not None:
        query = query.filter(Agent.trust_score >= min_trust)

    # Filter by task_type in metadata.capabilities
    if task_type:
        # PostgreSQL JSONB containment check
        query = query.filter(
            Agent.metadata_["capabilities"].as_string().contains(task_type)
        )

    # Filter by tags
    if tags:
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        for tag in tag_list:
            query = query.filter(
                Agent.metadata_["tags"].as_string().contains(tag)
            )

    # Sort by trust_score descending
    query = query.order_by(Agent.trust_score.desc())

    total = query.count()
    agents = query.offset((page - 1) * page_size).limit(page_size).all()

    results = []
    for agent in agents:
        # Gather receipt stats for the agent
        from app.db.models import InteractionReceipt, EvidenceLevel
        from sqlalchemy import func

        receipt_counts = (
            db.query(
                InteractionReceipt.evidence_level,
                func.count(InteractionReceipt.id).label("cnt"),
            )
            .filter(
                or_(
                    InteractionReceipt.issuer_agent_id == agent.id,
                    InteractionReceipt.counterparty_agent_id == agent.id,
                )
            )
            .group_by(InteractionReceipt.evidence_level)
            .all()
        )
        counts_map = {row.evidence_level.value: row.cnt for row in receipt_counts}

        # Filter by evidence_preference (agent must have at least one receipt at that level)
        if evidence_preference:
            level_hierarchy = {"unilateral": 0, "bilateral": 1, "platform_verified": 2}
            preferred_level = level_hierarchy.get(evidence_preference, 0)
            agent_max_level = -1
            for level, cnt in counts_map.items():
                if cnt > 0 and level_hierarchy.get(level, 0) > agent_max_level:
                    agent_max_level = level_hierarchy.get(level, 0)
            if agent_max_level < preferred_level:
                continue

        results.append({
            "agent_id": agent.id,
            "handle": agent.handle,
            "display_name": agent.display_name,
            "trust_score": agent.trust_score,
            "verification_level": agent.verification_level.value,
            "metadata": agent.metadata_,
            "trust_score_updated_at": agent.trust_score_updated_at.isoformat() if agent.trust_score_updated_at else None,
            "receipt_stats": {
                "unilateral": counts_map.get("unilateral", 0),
                "bilateral": counts_map.get("bilateral", 0),
                "platform_verified": counts_map.get("platform_verified", 0),
                "total": sum(counts_map.values()),
            },
            "_why_ranked": {
                "trust_score": agent.trust_score,
                "verification_level": agent.verification_level.value,
                "total_receipts": sum(counts_map.values()),
            },
        })

    return {
        "results": results,
        "total": total,
        "page": page,
        "page_size": page_size,
        "filters_applied": {
            "task_type": task_type,
            "tags": tags,
            "min_trust": min_trust,
            "evidence_preference": evidence_preference,
        },
    }
