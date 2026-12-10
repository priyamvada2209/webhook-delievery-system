# Reliable Webhook Delivery System

A FastAPI-based Reliable Webhook Delivery System built incrementally.

## Feature 1: Webhook Subscription Management API

Registers, lists, retrieves, updates, and deletes webhook endpoint subscriptions backed by PostgreSQL, SQLAlchemy 2.0, and Alembic.

### Architecture

```text
app/
├── __init__.py
├── main.py                 # FastAPI app factory and router/handler registration
├── config.py               # Centralized Pydantic Settings
├── database.py             # SQLAlchemy 2.0 engine, SessionLocal, Base, get_db
├── core/
│   ├── logging.py          # Centralized logging configuration
│   └── exceptions.py       # Centralized error types and FastAPI handlers
└── subscriptions/
    ├── models.py           # Subscription SQLAlchemy 2.0 model
    ├── schemas.py          # Pydantic request/response schemas & validators
    ├── service.py          # Subscription business logic
    └── routes.py           # Thin FastAPI route handlers
alembic/                    # Database migrations
tests/
├── conftest.py             # Isolated test DB fixtures & TestClient
└── subscriptions/          # Per-endpoint and DB tests
```

## Setup

### 1. Install Dependencies

```bash
uv sync
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` and set your PostgreSQL connection strings:

```bash
cp .env.example .env
```

| Variable | Description |
|---|---|
| `APP_NAME` | Application title shown in OpenAPI/Swagger UI |
| `APP_ENV` | Environment name (`development`, `production`, etc.) |
| `DEBUG` | Enable FastAPI debug mode (`true` / `false`) |
| `LOG_LEVEL` | Logging level (`INFO`, `WARNING`, `ERROR`) |
| `DATABASE_URL` | PostgreSQL connection URL for the application database |
| `TEST_DATABASE_URL` | Isolated PostgreSQL connection URL for Pytest |
| `SECRET_ENCRYPTION_KEY` | Fernet key used to encrypt/decrypt subscription signing secrets at rest |

Generate a `SECRET_ENCRYPTION_KEY` with:

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

> Never commit `.env`, hardcode database credentials, or overwrite an existing `SECRET_ENCRYPTION_KEY` once subscriptions have been created.

### 3. Run Database Migrations

```bash
uv run alembic upgrade head
```

## Running the Application

```bash
uv run uvicorn app.main:app --reload
```

- Swagger UI: `http://127.0.0.1:8000/docs`
- OpenAPI Schema: `http://127.0.0.1:8000/openapi.json`
- Health Check: `http://127.0.0.1:8000/health`

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/subscriptions` | Register a new webhook subscription (returns generated `secret` once) |
| `GET` | `/api/v1/subscriptions` | List all registered subscriptions (excludes `secret`) |
| `GET` | `/api/v1/subscriptions/{subscription_id}` | Get a subscription by ID (excludes `secret`) |
| `PATCH` | `/api/v1/subscriptions/{subscription_id}` | Partially update `url`, `event_types`, or `is_active` |
| `DELETE` | `/api/v1/subscriptions/{subscription_id}` | Delete a subscription |

## Running Tests

Tests run against the isolated `TEST_DATABASE_URL` database and apply/roll back Alembic migrations automatically:

```bash
uv run pytest -v
```
