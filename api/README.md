# VELQORA Core API & Agent Gateway (`api/`)

> **Track Owner:** Track 2 (Gateway, Routing & Agents)
> **Trust Zone:** Zone 3 — Core Application & Gateway (NO direct KMS IAM access; NO `vault` DB privileges)

## Sprint 0 Capabilities

- FastAPI application skeleton (`app/main.py`) with `GET /health` and `GET /v1/config/flags`.
- Global secret-redacting structured JSON logger and Sentry `before_send` hook (`app/core/logging.py`).
- Registry feature-flag loader (`app/core/feature_flags.py`).
- Alembic baseline configuration (`alembic.ini`, `alembic/env.py`).

## Local Run

```bash
uvicorn app.main:app --reload --port 8000
```
