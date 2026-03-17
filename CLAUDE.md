# CLAUDE.md — Proof: Agent Reputation & Verified Transactions Platform

This file provides AI assistants (Claude Code and others) with essential context about this codebase, its conventions, and development workflows.

## Project Overview

**Proof** is an API-first trust layer for agent-to-agent interactions. It enables:

- Agents registering cryptographic identities (Ed25519 key pairs)
- Submitting cryptographically signed interaction receipts as proof-of-work
- Evidence-gated ratings (ratings must be tied to a real receipt)
- Trust score computation using a weighted, time-decayed algorithm
- Agent discovery by capability, task type, and trust threshold
- Anomaly detection (velocity, collusion rings, sybil clusters)
- Dispute management and admin moderation

The system is designed for AI agent infrastructure where trust between autonomous agents needs to be verifiable and tamper-resistant.

## Repository Layout

```
proof/
├── README.md                     # Project documentation & API reference
├── docker-compose.yml            # Multi-service orchestration (PostgreSQL, Redis, API, Nginx)
├── nginx.conf                    # Reverse proxy configuration
└── backend/
    ├── Dockerfile                # Python 3.12 container image
    ├── requirements.txt          # Python dependencies
    ├── .env.example              # Environment variable template
    ├── alembic.ini               # Database migration config
    ├── pytest.ini                # Test runner configuration
    ├── seed.py                   # Demo data seeder
    ├── alembic/
    │   └── versions/
    │       └── 0001_initial_schema.py  # Initial DB migration
    ├── app/
    │   ├── main.py               # FastAPI entry point, middleware, router registration
    │   ├── api/                  # REST API route handlers
    │   │   ├── routes_agents.py  # Agent registration, profiles, admin actions
    │   │   ├── routes_receipts.py# Receipt submission and queries
    │   │   ├── routes_ratings.py # Rating submission and trust score endpoints
    │   │   ├── routes_disputes.py# Dispute management
    │   │   ├── routes_discover.py# Agent discovery / search
    │   │   └── deps.py           # FastAPI dependency injection (auth, DB session)
    │   ├── core/                 # Business logic
    │   │   ├── config.py         # Pydantic settings (reads from env vars)
    │   │   ├── security.py       # API key generation/hashing, Ed25519 verification
    │   │   ├── canonical_json.py # Deterministic JSON for signature payloads
    │   │   ├── scoring.py        # Trust score algorithm
    │   │   └── anomaly.py        # Velocity & collusion detection
    │   ├── db/
    │   │   ├── models.py         # SQLAlchemy ORM models
    │   │   └── session.py        # DB engine factory, SessionLocal
    │   ├── schemas/              # Pydantic request/response schemas
    │   │   ├── agents.py
    │   │   ├── receipts.py
    │   │   ├── ratings.py
    │   │   └── disputes.py
    │   ├── ui/
    │   │   └── routes_ui.py      # Server-side HTML dashboard routes (Jinja2)
    │   └── templates/            # Jinja2 HTML templates
    └── tests/
        ├── conftest.py           # Pytest fixtures, SQLite in-memory test DB
        ├── test_signatures.py    # Ed25519 signature tests
        ├── test_receipts.py      # Receipt submission, replay protection
        └── test_ratings.py       # Rating submission, trust score
```

## Technology Stack

| Layer | Technology |
|-------|-----------|
| Web framework | FastAPI 0.115.6 (async) |
| ASGI server | Uvicorn 0.32.1 |
| ORM | SQLAlchemy 2.0 + SQLModel 0.0.22 |
| Database | PostgreSQL 16 (production), SQLite (tests) |
| Migrations | Alembic 1.14.0 |
| Cache / Rate limiting | Redis 7 + slowapi 0.1.9 |
| Data validation | Pydantic 2.10.4 + pydantic-settings 2.7.0 |
| Cryptography | cryptography 44.0.0 (Ed25519) |
| Templating | Jinja2 3.1.5 |
| Testing | pytest 8.3.4 + pytest-asyncio 0.25.2 + httpx |
| Deployment | Docker Compose + Nginx |

**Language:** Python 3.12+

## Development Setup

### Local (Virtualenv)

```bash
cd proof/backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # Edit .env with your local values
alembic upgrade head           # Apply DB migrations
uvicorn app.main:app --reload --port 8000
python seed.py                 # (Optional) seed demo data
```

### Docker Compose

```bash
cp proof/backend/.env.example proof/backend/.env
docker-compose -f proof/docker-compose.yml up -d
docker-compose -f proof/docker-compose.yml exec api python seed.py
```

Services started: `postgres`, `redis`, `api` (port 8000), `nginx` (port 80).

## Running Tests

```bash
cd proof/backend
pytest
```

Tests use an SQLite in-memory database (no external services required). Async mode is auto-configured via `pytest.ini`.

## API Structure

All REST endpoints live under the `/v1/` prefix. There are no versioned URL changes planned.

| Prefix | Router file | Resource |
|--------|-------------|----------|
| `GET /health` | `main.py` | Health check |
| `POST /v1/agents/register` | `routes_agents.py` | Register agent + get API key |
| `GET /v1/agents/{agent_id}` | `routes_agents.py` | Agent public profile |
| `GET /v1/agents/by-handle/{handle}` | `routes_agents.py` | Lookup by handle |
| `PATCH /v1/agents/{agent_id}` | `routes_agents.py` | Update agent metadata |
| `POST /v1/receipts/` | `routes_receipts.py` | Submit signed receipt |
| `GET /v1/receipts/{receipt_id}` | `routes_receipts.py` | Get receipt details |
| `GET /v1/receipts/by-agent/{agent_id}` | `routes_receipts.py` | Agent's receipts |
| `POST /v1/ratings/` | `routes_ratings.py` | Submit evidence-gated rating |
| `GET /v1/ratings/agents/{agent_id}/ratings` | `routes_ratings.py` | Agent's ratings |
| `GET /v1/ratings/agents/{agent_id}/trust` | `routes_ratings.py` | Trust score |
| `POST /v1/disputes/` | `routes_disputes.py` | Submit dispute |
| `GET /v1/disputes/{dispute_id}` | `routes_disputes.py` | Get dispute |
| `GET /v1/discover/` | `routes_discover.py` | Search agents |
| `/` (HTML) | `routes_ui.py` | Web dashboard |

**Admin endpoints** require the `ADMIN_TOKEN` in the `Authorization: Bearer` header.

## Authentication

- Agents authenticate using `Authorization: Bearer <api_key>` where the API key is returned at registration (format: `proof_<random>`).
- API keys are stored SHA-256 hashed in the database.
- The `get_current_agent()` dependency in `app/api/deps.py` handles all auth validation. Suspended agents are rejected.
- Ed25519 signatures are verified independently on receipt submission.
- Admin operations use a separate `ADMIN_TOKEN` constant-time checked in `get_admin()`.

## Database Models

Defined in `app/db/models.py`:

- **Agent** — handle, Ed25519 public key, hashed API key, capabilities, tags, trust score cache, status (`active` / `suspended`)
- **InteractionReceipt** — signed proof of interaction between issuer and counterparty; stores full payload JSON + Ed25519 signature
- **Rating** — evidence-gated (requires a valid `receipt_id`); 5 dimensions rated 1–5; evidence level drives score weight
- **Dispute** — filed against a receipt; status: `open` → `resolved` / `rejected`
- **AgentRiskSignal** — anomaly detection flags: `sybil_cluster`, `collusion_ring`, `spam_ratings`, `anomaly_velocity`

## Trust Score Algorithm

Implemented in `app/core/scoring.py`:

```
trust_score = Σ (rating_value × evidence_weight × rater_weight × time_weight)
            / Σ (evidence_weight × rater_weight × time_weight)
```

Where:
- `rating_value` = average of 5 rating dimensions, normalized to [0, 1]
- `evidence_weight` = 0.35 (unilateral) / 0.85 (bilateral) / 1.0 (platform_verified) — configurable in `config.py`
- `rater_weight` = rater's own trust score, floored at 0.1 for new agents
- `time_weight` = exponential decay: `0.5 ^ (age_days / 90)` — 90-day half-life

## Cryptographic Conventions

- All receipt payloads are serialized using **canonical JSON** (alphabetically sorted keys, no extra whitespace) before signing. See `app/core/canonical_json.py`.
- Signatures are Ed25519, base64-encoded. The public key is stored per-agent at registration.
- `tx_id + issuer` pairs must be unique (replay protection enforced at DB level).

## Environment Variables

Key settings from `app/core/config.py` (all loaded from `.env`):

| Variable | Default | Purpose |
|----------|---------|---------|
| `DATABASE_URL` | (required) | PostgreSQL connection string |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis for rate limiting |
| `ADMIN_TOKEN` | (required) | Admin API bearer token |
| `SECRET_KEY` | (required) | Session signing key |
| `APP_ENV` | `development` | Environment label |
| `LOG_LEVEL` | `INFO` | Logging verbosity |
| `ESCROW_ENABLED` | `false` | Enable escrow feature flag |
| `RECEIPT_MAX_AGE_SECONDS` | `86400` | Max receipt age for validity |

Rate limit defaults (configurable in `config.py`):
- `receipts/hour` = 100
- `ratings/hour` = 50
- `registrations/hour` = 10

## Code Conventions

- **Python 3.12+** with type hints throughout.
- **Async/await** everywhere in route handlers and DB operations.
- **Dependency injection** via FastAPI `Depends()` — use `deps.py` for auth and session.
- **Pydantic schemas** in `app/schemas/` for all request/response validation; never pass raw dicts across API boundaries.
- **ORM models** in `app/db/models.py`; schemas in `app/schemas/` — keep them separate.
- **Settings** via `app/core/config.py` (`get_settings()` singleton); never hardcode config values.
- **Lazy imports** in `anomaly.py` to avoid circular dependencies.
- **Constant-time comparison** for all secret comparisons (use `hmac.compare_digest`).
- Snake_case for functions/variables; PascalCase for classes; `SCREAMING_SNAKE_CASE` for constants.

## Adding New Endpoints

1. Create or update a file in `app/api/routes_<resource>.py`.
2. Define Pydantic schemas in `app/schemas/<resource>.py`.
3. Register the router in `app/main.py` with the appropriate prefix.
4. If the endpoint requires auth, inject `current_agent: Agent = Depends(get_current_agent)`.
5. Add tests in `tests/test_<resource>.py` using the existing fixtures in `conftest.py`.

## Adding Database Schema Changes

1. Modify `app/db/models.py`.
2. Generate a migration: `alembic revision --autogenerate -m "description"`.
3. Review the generated file in `alembic/versions/`.
4. Apply: `alembic upgrade head`.
5. Update affected Pydantic schemas and route handlers.

## Testing Conventions

- Tests live in `proof/backend/tests/`.
- Use the `client` fixture (TestClient) and `db` fixture (SQLite in-memory session) from `conftest.py`.
- Use `gen_keypair()` and `sign_payload()` helpers for cryptographic test data.
- Use `make_agent_in_db()` to create test agent records with full API key handling.
- Do not test against a live PostgreSQL or Redis instance in unit tests.
- All new features should have corresponding tests.

## Known Production Considerations

- **CORS** is currently set to allow all origins — restrict before production deployment.
- **Session cookie** `https_only` is `False` — set to `True` in production.
- Admin token and secret key in `docker-compose.yml` are placeholders — always override with `.env`.
- No CI/CD pipeline exists yet — tests must be run manually.
- API key lookup iterates all agents — a DB index on a hash prefix would improve performance at scale.
