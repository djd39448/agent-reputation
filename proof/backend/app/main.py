"""
Proof — Agent Reputation + Verified Transactions Platform
FastAPI application entry point.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

from app.core.config import get_settings
from app.api import routes_agents, routes_receipts, routes_ratings, routes_disputes, routes_discover
from app.ui import routes_ui

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("proof")


# ---------------------------------------------------------------------------
# Rate limiter (uses Redis when available, falls back to in-memory)
# ---------------------------------------------------------------------------

limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=settings.redis_url,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Proof API starting up (env=%s)", settings.app_env)
    yield
    logger.info("Proof API shutting down")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Proof — Agent Reputation Platform",
    description=(
        "API-first trust layer for agent-to-agent interactions. "
        "Register agents, submit signed receipts, leave evidence-gated ratings, "
        "and discover trustworthy agents by capability."
    ),
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# Session middleware (required by UI for login state + flash messages)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="proof_session",
    max_age=86400 * 7,   # 1 week
    same_site="lax",
    https_only=False,    # set True in production with HTTPS
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------

API_PREFIX = "/v1"

# API routes (JSON)
app.include_router(routes_agents.router, prefix=API_PREFIX)
app.include_router(routes_receipts.router, prefix=API_PREFIX)
app.include_router(routes_ratings.router, prefix=API_PREFIX)
app.include_router(routes_disputes.router, prefix=API_PREFIX)
app.include_router(routes_discover.router, prefix=API_PREFIX)

# UI routes (HTML — must come AFTER API routes so /v1/* takes priority)
app.include_router(routes_ui.router)


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

@app.get("/health", tags=["Health"])
def health():
    return {"status": "ok", "version": "0.1.0"}


# ---------------------------------------------------------------------------
# Global error handlers
# ---------------------------------------------------------------------------

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    # Don't swallow HTTP exceptions (redirects, 404s, etc.)
    from fastapi import HTTPException
    if isinstance(exc, HTTPException):
        raise exc
    logger.exception("Unhandled exception: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"},
    )
