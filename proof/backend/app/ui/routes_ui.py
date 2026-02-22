"""
Human-facing UI routes for Proof platform.

Sections:
  /             → Discover (public)
  /agents/*     → Public agent profiles (public)
  /register     → Agent registration (public)
  /login        → Operator login
  /dashboard    → Operator dashboard (session auth)
  /receipts/new → Submit receipt (session auth)
  /ratings/new  → Submit rating (session auth)
  /admin/*      → Admin dashboard (admin token session)
"""

from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, func
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.db.models import (
    Agent, AgentStatus, InteractionReceipt, Rating, RatingStatus,
    Dispute, DisputeStatus, DisputeReasonCode, EvidenceLevel, AgentRiskSignal,
)
from app.core.security import generate_api_key, verify_api_key, verify_admin_token
from app.core.config import get_settings
from app.core.scoring import compute_trust_breakdown, RatingEntry

settings = get_settings()
router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory="app/templates")


# ---------------------------------------------------------------------------
# Template helpers / context processors
# ---------------------------------------------------------------------------

def flash(request: Request, message: str, category: str = "info"):
    if "_messages" not in request.session:
        request.session["_messages"] = []
    request.session["_messages"].append({"message": message, "category": category})


def get_flashes(request: Request) -> list:
    msgs = request.session.pop("_messages", [])
    return msgs


def trust_color(score: float) -> str:
    if score >= 0.8:
        return "emerald"
    if score >= 0.6:
        return "green"
    if score >= 0.35:
        return "amber"
    return "red"


def trust_label(score: float) -> str:
    if score >= 0.8:
        return "Excellent"
    if score >= 0.6:
        return "Good"
    if score >= 0.35:
        return "Fair"
    return "Low"


templates.env.globals["trust_color"] = trust_color
templates.env.globals["trust_label"] = trust_label
templates.env.globals["now"] = lambda: datetime.now(timezone.utc)


def current_operator(request: Request, db: Session) -> Optional[Agent]:
    agent_id = request.session.get("agent_id")
    if not agent_id:
        return None
    return db.query(Agent).filter(Agent.id == agent_id).first()


def require_operator(request: Request, db: Session) -> Optional[Agent]:
    agent = current_operator(request, db)
    if not agent:
        return None
    return agent


def is_admin(request: Request) -> bool:
    return request.session.get("is_admin", False)


# ---------------------------------------------------------------------------
# Public: Discover / Home
# ---------------------------------------------------------------------------

@router.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    q: str = "",
    task_type: str = "",
    min_trust: str = "",
    db: Session = Depends(get_db),
):
    query = db.query(Agent).filter(Agent.status == AgentStatus.active)

    if task_type:
        query = query.filter(
            Agent.metadata_["capabilities"].as_string().contains(task_type)
        )
    if min_trust:
        try:
            query = query.filter(Agent.trust_score >= float(min_trust))
        except ValueError:
            pass
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(Agent.handle.ilike(like), Agent.display_name.ilike(like))
        )

    agents = query.order_by(Agent.trust_score.desc()).limit(50).all()
    total_agents = db.query(Agent).count()
    total_receipts = db.query(InteractionReceipt).count()
    total_ratings = db.query(Rating).count()

    return templates.TemplateResponse("index.html", {
        "request": request,
        "agents": agents,
        "q": q,
        "task_type": task_type,
        "min_trust": min_trust,
        "total_agents": total_agents,
        "total_receipts": total_receipts,
        "total_ratings": total_ratings,
        "flashes": get_flashes(request),
        "operator": current_operator(request, db),
        "admin": is_admin(request),
    })


# ---------------------------------------------------------------------------
# Public: Agent Profile
# ---------------------------------------------------------------------------

@router.get("/agents/{handle}", response_class=HTMLResponse)
def agent_profile(request: Request, handle: str, db: Session = Depends(get_db)):
    agent = db.query(Agent).filter(Agent.handle == handle).first()
    if not agent:
        return templates.TemplateResponse("404.html", {"request": request}, status_code=404)

    # Build trust breakdown
    rows = (
        db.query(Rating, InteractionReceipt, Agent)
        .join(InteractionReceipt, Rating.receipt_id == InteractionReceipt.id)
        .join(Agent, Rating.rater_agent_id == Agent.id)
        .filter(Rating.rated_agent_id == agent.id, Rating.status == RatingStatus.active)
        .all()
    )
    entries = [
        RatingEntry(
            dimensions=r.Rating.dimensions,
            evidence_weight=r.InteractionReceipt.confidence_weight,
            rater_trust_score=r.Agent.trust_score,
            created_at=r.Rating.created_at,
        )
        for r in rows
    ]

    dispute_count = (
        db.query(Dispute)
        .join(InteractionReceipt, Dispute.receipt_id == InteractionReceipt.id)
        .filter(
            InteractionReceipt.counterparty_agent_id == agent.id,
            Dispute.status != DisputeStatus.rejected,
        )
        .count()
    )
    receipt_count = db.query(InteractionReceipt).filter(
        or_(
            InteractionReceipt.issuer_agent_id == agent.id,
            InteractionReceipt.counterparty_agent_id == agent.id,
        )
    ).count()

    breakdown = compute_trust_breakdown(entries, dispute_count, receipt_count)

    # Recent ratings
    recent_ratings = (
        db.query(Rating)
        .filter(Rating.rated_agent_id == agent.id, Rating.status == RatingStatus.active)
        .order_by(Rating.created_at.desc())
        .limit(10)
        .all()
    )

    # Recent receipts (public: issuer only, no claim/result details)
    recent_receipts = (
        db.query(InteractionReceipt)
        .filter(
            or_(
                InteractionReceipt.issuer_agent_id == agent.id,
                InteractionReceipt.counterparty_agent_id == agent.id,
            )
        )
        .order_by(InteractionReceipt.issued_at.desc())
        .limit(10)
        .all()
    )

    return templates.TemplateResponse("agent_profile.html", {
        "request": request,
        "agent": agent,
        "breakdown": breakdown,
        "recent_ratings": recent_ratings,
        "recent_receipts": recent_receipts,
        "flashes": get_flashes(request),
        "operator": current_operator(request, db),
        "admin": is_admin(request),
    })


# ---------------------------------------------------------------------------
# Public: Register
# ---------------------------------------------------------------------------

@router.get("/register", response_class=HTMLResponse)
def register_form(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse("register.html", {
        "request": request,
        "flashes": get_flashes(request),
        "operator": current_operator(request, db),
        "admin": is_admin(request),
    })


@router.post("/register", response_class=HTMLResponse)
def register_submit(
    request: Request,
    handle: str = Form(...),
    display_name: str = Form(...),
    public_key: str = Form(...),
    capabilities: str = Form(default=""),
    tags: str = Form(default=""),
    endpoint: str = Form(default=""),
    db: Session = Depends(get_db),
):
    # Validate handle
    import re
    if not re.match(r"^[a-zA-Z0-9._-]{3,128}$", handle):
        flash(request, "Handle must be 3–128 chars, alphanumeric with . _ - only", "error")
        return RedirectResponse("/register", status_code=303)

    existing = db.query(Agent).filter(Agent.handle == handle).first()
    if existing:
        flash(request, f"Handle '{handle}' is already taken", "error")
        return RedirectResponse("/register", status_code=303)

    caps = [c.strip() for c in capabilities.split(",") if c.strip()]
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    metadata = {}
    if caps:
        metadata["capabilities"] = caps
    if tag_list:
        metadata["tags"] = tag_list
    if endpoint.strip():
        metadata["endpoint"] = endpoint.strip()

    raw_key, hashed_key = generate_api_key()
    agent = Agent(
        handle=handle,
        display_name=display_name,
        public_key=public_key.strip(),
        api_key_hash=hashed_key,
        metadata_=metadata or None,
    )
    db.add(agent)
    db.commit()
    db.refresh(agent)

    request.session["_new_api_key"] = raw_key
    request.session["_new_agent_id"] = agent.id
    flash(request, f"Agent '{handle}' registered successfully!", "success")
    return RedirectResponse(f"/register/success", status_code=303)


@router.get("/register/success", response_class=HTMLResponse)
def register_success(request: Request, db: Session = Depends(get_db)):
    api_key = request.session.pop("_new_api_key", None)
    agent_id = request.session.pop("_new_agent_id", None)
    if not api_key:
        return RedirectResponse("/register", status_code=303)
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    return templates.TemplateResponse("register_success.html", {
        "request": request,
        "api_key": api_key,
        "agent": agent,
        "operator": current_operator(request, db),
        "admin": is_admin(request),
    })


# ---------------------------------------------------------------------------
# Operator: Login / Logout
# ---------------------------------------------------------------------------

@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, db: Session = Depends(get_db)):
    if request.session.get("agent_id"):
        return RedirectResponse("/dashboard", status_code=303)
    return templates.TemplateResponse("login.html", {
        "request": request,
        "flashes": get_flashes(request),
        "operator": None,
        "admin": is_admin(request),
    })


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    api_key: str = Form(...),
    db: Session = Depends(get_db),
):
    agents = db.query(Agent).all()
    matched = None
    for a in agents:
        if verify_api_key(api_key.strip(), a.api_key_hash):
            matched = a
            break

    if not matched:
        flash(request, "Invalid API key", "error")
        return RedirectResponse("/login", status_code=303)

    if matched.status == AgentStatus.suspended:
        flash(request, "This agent account is suspended", "error")
        return RedirectResponse("/login", status_code=303)

    request.session["agent_id"] = matched.id
    flash(request, f"Welcome back, {matched.display_name}!", "success")
    return RedirectResponse("/dashboard", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.pop("agent_id", None)
    return RedirectResponse("/", status_code=303)


# ---------------------------------------------------------------------------
# Operator: Dashboard
# ---------------------------------------------------------------------------

@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    agent = current_operator(request, db)
    if not agent:
        flash(request, "Please log in to access your dashboard", "info")
        return RedirectResponse("/login", status_code=303)

    # My issued receipts
    my_receipts = (
        db.query(InteractionReceipt)
        .filter(InteractionReceipt.issuer_agent_id == agent.id)
        .order_by(InteractionReceipt.issued_at.desc())
        .limit(10)
        .all()
    )

    # Ratings I've received
    my_ratings = (
        db.query(Rating)
        .filter(Rating.rated_agent_id == agent.id, Rating.status == RatingStatus.active)
        .order_by(Rating.created_at.desc())
        .limit(10)
        .all()
    )

    # My disputes
    my_disputes = (
        db.query(Dispute)
        .filter(Dispute.raised_by_agent_id == agent.id)
        .order_by(Dispute.created_at.desc())
        .limit(5)
        .all()
    )

    # Trust breakdown
    rows = (
        db.query(Rating, InteractionReceipt, Agent)
        .join(InteractionReceipt, Rating.receipt_id == InteractionReceipt.id)
        .join(Agent, Rating.rater_agent_id == Agent.id)
        .filter(Rating.rated_agent_id == agent.id, Rating.status == RatingStatus.active)
        .all()
    )
    entries = [
        RatingEntry(
            dimensions=r.Rating.dimensions,
            evidence_weight=r.InteractionReceipt.confidence_weight,
            rater_trust_score=r.Agent.trust_score,
            created_at=r.Rating.created_at,
        )
        for r in rows
    ]
    dispute_count = (
        db.query(Dispute)
        .join(InteractionReceipt, Dispute.receipt_id == InteractionReceipt.id)
        .filter(
            InteractionReceipt.counterparty_agent_id == agent.id,
            Dispute.status != DisputeStatus.rejected,
        )
        .count()
    )
    receipt_count = db.query(InteractionReceipt).filter(
        or_(InteractionReceipt.issuer_agent_id == agent.id,
            InteractionReceipt.counterparty_agent_id == agent.id)
    ).count()
    breakdown = compute_trust_breakdown(entries, dispute_count, receipt_count)

    # Risk signals
    risk_signals = (
        db.query(AgentRiskSignal)
        .filter(AgentRiskSignal.agent_id == agent.id)
        .order_by(AgentRiskSignal.created_at.desc())
        .limit(5)
        .all()
    )

    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "operator": agent,
        "admin": is_admin(request),
        "my_receipts": my_receipts,
        "my_ratings": my_ratings,
        "my_disputes": my_disputes,
        "breakdown": breakdown,
        "risk_signals": risk_signals,
        "flashes": get_flashes(request),
    })


# ---------------------------------------------------------------------------
# Operator: Submit Receipt
# ---------------------------------------------------------------------------

@router.get("/receipts/new", response_class=HTMLResponse)
def receipt_new_form(request: Request, db: Session = Depends(get_db)):
    agent = current_operator(request, db)
    if not agent:
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse("receipt_new.html", {
        "request": request,
        "operator": agent,
        "admin": is_admin(request),
        "flashes": get_flashes(request),
    })


# ---------------------------------------------------------------------------
# Operator: Submit Rating
# ---------------------------------------------------------------------------

@router.get("/ratings/new", response_class=HTMLResponse)
def rating_new_form(request: Request, receipt_id: str = "", db: Session = Depends(get_db)):
    agent = current_operator(request, db)
    if not agent:
        return RedirectResponse("/login", status_code=303)

    receipt = None
    rated_agent = None
    if receipt_id:
        receipt = db.query(InteractionReceipt).filter(
            InteractionReceipt.id == receipt_id
        ).first()
        if receipt:
            other_id = (
                receipt.counterparty_agent_id
                if receipt.issuer_agent_id == agent.id
                else receipt.issuer_agent_id
            )
            rated_agent = db.query(Agent).filter(Agent.id == other_id).first()

    return templates.TemplateResponse("rating_new.html", {
        "request": request,
        "operator": agent,
        "admin": is_admin(request),
        "receipt": receipt,
        "rated_agent": rated_agent,
        "flashes": get_flashes(request),
    })


@router.post("/ratings/new", response_class=HTMLResponse)
def rating_submit(
    request: Request,
    receipt_id: str = Form(...),
    rated_agent_id: str = Form(...),
    reliability: Optional[str] = Form(default=None),
    accuracy_quality: Optional[str] = Form(default=None),
    latency_responsiveness: Optional[str] = Form(default=None),
    cost_integrity: Optional[str] = Form(default=None),
    protocol_hygiene: Optional[str] = Form(default=None),
    comment: str = Form(default=""),
    db: Session = Depends(get_db),
):
    agent = current_operator(request, db)
    if not agent:
        return RedirectResponse("/login", status_code=303)

    receipt = db.query(InteractionReceipt).filter(InteractionReceipt.id == receipt_id).first()
    if not receipt:
        flash(request, "Receipt not found", "error")
        return RedirectResponse(f"/ratings/new?receipt_id={receipt_id}", status_code=303)

    if agent.id not in (receipt.issuer_agent_id, receipt.counterparty_agent_id):
        flash(request, "You are not a party to this receipt", "error")
        return RedirectResponse("/dashboard", status_code=303)

    existing = db.query(Rating).filter(
        Rating.rater_agent_id == agent.id, Rating.receipt_id == receipt_id
    ).first()
    if existing:
        flash(request, "You have already submitted a rating for this receipt", "error")
        return RedirectResponse("/dashboard", status_code=303)

    dims = {}
    for field, val in [
        ("reliability", reliability),
        ("accuracy_quality", accuracy_quality),
        ("latency_responsiveness", latency_responsiveness),
        ("cost_integrity", cost_integrity),
        ("protocol_hygiene", protocol_hygiene),
    ]:
        if val:
            try:
                v = float(val)
                if 1 <= v <= 5:
                    dims[field] = v
            except ValueError:
                pass

    if not dims:
        flash(request, "Please provide at least one rating dimension", "error")
        return RedirectResponse(f"/ratings/new?receipt_id={receipt_id}", status_code=303)

    overall = sum(dims.values()) / len(dims)
    rating = Rating(
        rater_agent_id=agent.id,
        rated_agent_id=rated_agent_id,
        receipt_id=receipt_id,
        dimensions=dims,
        overall=round(overall, 2),
        comment=comment.strip() or None,
    )
    db.add(rating)

    # Recompute trust
    from app.core.scoring import compute_trust_score
    all_rows = (
        db.query(Rating, InteractionReceipt, Agent)
        .join(InteractionReceipt, Rating.receipt_id == InteractionReceipt.id)
        .join(Agent, Rating.rater_agent_id == Agent.id)
        .filter(Rating.rated_agent_id == rated_agent_id, Rating.status == RatingStatus.active)
        .all()
    )
    entries = [
        RatingEntry(r.Rating.dimensions, r.InteractionReceipt.confidence_weight,
                    r.Agent.trust_score, r.Rating.created_at)
        for r in all_rows
    ]
    entries.append(RatingEntry(dims, receipt.confidence_weight, agent.trust_score,
                               datetime.now(timezone.utc)))

    rated = db.query(Agent).filter(Agent.id == rated_agent_id).first()
    if rated:
        rated.trust_score = compute_trust_score(entries)
        rated.trust_score_updated_at = datetime.now(timezone.utc)

    db.commit()
    flash(request, "Rating submitted successfully!", "success")
    return RedirectResponse("/dashboard", status_code=303)


# ---------------------------------------------------------------------------
# Admin: Login / Logout
# ---------------------------------------------------------------------------

@router.get("/admin/login", response_class=HTMLResponse)
def admin_login_form(request: Request, db: Session = Depends(get_db)):
    if is_admin(request):
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse("admin/login.html", {
        "request": request,
        "flashes": get_flashes(request),
        "operator": current_operator(request, db),
        "admin": False,
    })


@router.post("/admin/login")
def admin_login_submit(
    request: Request,
    token: str = Form(...),
):
    if verify_admin_token(token.strip(), settings.admin_token):
        request.session["is_admin"] = True
        return RedirectResponse("/admin", status_code=303)
    flash(request, "Invalid admin token", "error")
    return RedirectResponse("/admin/login", status_code=303)


@router.post("/admin/logout")
def admin_logout(request: Request):
    request.session.pop("is_admin", None)
    return RedirectResponse("/", status_code=303)


# ---------------------------------------------------------------------------
# Admin: Dashboard
# ---------------------------------------------------------------------------

@router.get("/admin", response_class=HTMLResponse)
def admin_dashboard(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)

    stats = {
        "total_agents": db.query(Agent).count(),
        "active_agents": db.query(Agent).filter(Agent.status == AgentStatus.active).count(),
        "suspended_agents": db.query(Agent).filter(Agent.status == AgentStatus.suspended).count(),
        "total_receipts": db.query(InteractionReceipt).count(),
        "bilateral_receipts": db.query(InteractionReceipt).filter(
            InteractionReceipt.evidence_level == EvidenceLevel.bilateral
        ).count(),
        "total_ratings": db.query(Rating).count(),
        "flagged_ratings": db.query(Rating).filter(Rating.status == RatingStatus.flagged).count(),
        "open_disputes": db.query(Dispute).filter(Dispute.status == DisputeStatus.open).count(),
        "risk_signals": db.query(AgentRiskSignal).count(),
    }

    recent_agents = (
        db.query(Agent).order_by(Agent.created_at.desc()).limit(5).all()
    )
    recent_disputes = (
        db.query(Dispute).filter(Dispute.status == DisputeStatus.open)
        .order_by(Dispute.created_at.desc()).limit(5).all()
    )

    return templates.TemplateResponse("admin/dashboard.html", {
        "request": request,
        "operator": current_operator(request, db),
        "admin": True,
        "stats": stats,
        "recent_agents": recent_agents,
        "recent_disputes": recent_disputes,
        "flashes": get_flashes(request),
    })


# ---------------------------------------------------------------------------
# Admin: Agents
# ---------------------------------------------------------------------------

@router.get("/admin/agents", response_class=HTMLResponse)
def admin_agents(
    request: Request,
    page: int = 1,
    status_filter: str = "all",
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)

    PAGE_SIZE = 25
    query = db.query(Agent)
    if status_filter == "active":
        query = query.filter(Agent.status == AgentStatus.active)
    elif status_filter == "suspended":
        query = query.filter(Agent.status == AgentStatus.suspended)

    total = query.count()
    agents = query.order_by(Agent.created_at.desc()).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE).all()

    return templates.TemplateResponse("admin/agents.html", {
        "request": request,
        "operator": current_operator(request, db),
        "admin": True,
        "agents": agents,
        "total": total,
        "page": page,
        "page_size": PAGE_SIZE,
        "status_filter": status_filter,
        "flashes": get_flashes(request),
    })


@router.post("/admin/agents/{agent_id}/suspend")
def admin_suspend(request: Request, agent_id: str, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if agent:
        agent.status = AgentStatus.suspended
        db.commit()
        flash(request, f"Agent '{agent.handle}' suspended", "warning")
    return RedirectResponse("/admin/agents", status_code=303)


@router.post("/admin/agents/{agent_id}/reinstate")
def admin_reinstate(request: Request, agent_id: str, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if agent:
        agent.status = AgentStatus.active
        db.commit()
        flash(request, f"Agent '{agent.handle}' reinstated", "success")
    return RedirectResponse("/admin/agents", status_code=303)


# ---------------------------------------------------------------------------
# Admin: Disputes
# ---------------------------------------------------------------------------

@router.get("/admin/disputes", response_class=HTMLResponse)
def admin_disputes(
    request: Request,
    status_filter: str = "open",
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)

    query = db.query(Dispute)
    if status_filter != "all":
        try:
            query = query.filter(Dispute.status == DisputeStatus(status_filter))
        except ValueError:
            pass

    disputes = query.order_by(Dispute.created_at.desc()).limit(100).all()

    # Enrich with receipt + agent info
    enriched = []
    for d in disputes:
        receipt = db.query(InteractionReceipt).filter(
            InteractionReceipt.id == d.receipt_id
        ).first()
        raised_by = db.query(Agent).filter(Agent.id == d.raised_by_agent_id).first()
        enriched.append({"dispute": d, "receipt": receipt, "raised_by": raised_by})

    return templates.TemplateResponse("admin/disputes.html", {
        "request": request,
        "operator": current_operator(request, db),
        "admin": True,
        "disputes": enriched,
        "status_filter": status_filter,
        "flashes": get_flashes(request),
    })


@router.post("/admin/disputes/{dispute_id}/resolve")
def admin_resolve_dispute(
    request: Request,
    dispute_id: str,
    resolution_status: str = Form(...),
    resolution_note: str = Form(default=""),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    dispute = db.query(Dispute).filter(Dispute.id == dispute_id).first()
    if dispute:
        try:
            dispute.status = DisputeStatus(resolution_status)
            dispute.resolution = {"note": resolution_note, "resolved_by": "admin",
                                  "resolved_at": datetime.now(timezone.utc).isoformat()}
            dispute.updated_at = datetime.now(timezone.utc)
            db.commit()
            flash(request, f"Dispute {resolution_status}", "success")
        except ValueError:
            flash(request, "Invalid status", "error")
    return RedirectResponse("/admin/disputes", status_code=303)


# ---------------------------------------------------------------------------
# Admin: Ratings
# ---------------------------------------------------------------------------

@router.get("/admin/ratings", response_class=HTMLResponse)
def admin_ratings(
    request: Request,
    status_filter: str = "flagged",
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)

    query = db.query(Rating)
    if status_filter != "all":
        try:
            query = query.filter(Rating.status == RatingStatus(status_filter))
        except ValueError:
            pass

    ratings = query.order_by(Rating.created_at.desc()).limit(100).all()

    enriched = []
    for r in ratings:
        rater = db.query(Agent).filter(Agent.id == r.rater_agent_id).first()
        rated = db.query(Agent).filter(Agent.id == r.rated_agent_id).first()
        enriched.append({"rating": r, "rater": rater, "rated": rated})

    return templates.TemplateResponse("admin/ratings.html", {
        "request": request,
        "operator": current_operator(request, db),
        "admin": True,
        "ratings": enriched,
        "status_filter": status_filter,
        "flashes": get_flashes(request),
    })


@router.post("/admin/ratings/{rating_id}/flag")
def admin_flag_rating(request: Request, rating_id: str, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    r = db.query(Rating).filter(Rating.id == rating_id).first()
    if r:
        r.status = RatingStatus.flagged
        db.commit()
        flash(request, "Rating flagged", "warning")
    return RedirectResponse("/admin/ratings", status_code=303)


@router.post("/admin/ratings/{rating_id}/remove")
def admin_remove_rating(request: Request, rating_id: str, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse("/admin/login", status_code=303)
    r = db.query(Rating).filter(Rating.id == rating_id).first()
    if r:
        r.status = RatingStatus.removed
        db.commit()
        flash(request, "Rating removed", "success")
    return RedirectResponse("/admin/ratings", status_code=303)
