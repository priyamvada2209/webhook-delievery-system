# Reliable Webhook Delivery System

A FastAPI-based Reliable Webhook Delivery System with multi-tenant API-key authentication, encrypted subscription secrets, atomic event ingestion, Celery/Redis background delivery, exponential-backoff retries, delivery attempt history, HMAC-SHA256 signing, and SSRF protections.

## Architecture Overview

```text
Client ──(X-API-Key)──▶ FastAPI API ──(Single Tx)──▶ PostgreSQL (events + pending deliveries)
                                                          ▲
Celery Beat ──(periodic)──▶ Dispatcher Task               │
                                │                         │
                                ├── Recover stale leases ─┤
                                ├── SKIP LOCKED claim ────┤
                                ▼                         │
                              Redis Broker                │
                                │                         │
                                ▼                         │
                           Celery Worker ─────────────────┘
                                │
                                ▼ (HTTPX POST + HMAC-SHA256)
                         Subscriber Webhook URL
```

- **PostgreSQL is the source of truth**: Pending deliveries, retry schedules (`next_attempt_at`), processing leases (`processing_started_at`, `claim_token`), and attempt history (`delivery_attempts`) are persisted in PostgreSQL.
- **Redis is the task broker**: Celery Beat periodically triggers `dispatch_due_deliveries_task` to claim due deliveries with `SELECT ... FOR UPDATE SKIP LOCKED` and enqueue `deliver_webhook_task` jobs. If Redis is temporarily unavailable, claims are released back to `pending` so no work is lost.
- **At-least-once delivery semantics**: Because worker crashes or network timeouts can occur after a receiver processes a request, deliveries are **at-least-once** (not exactly-once). Webhook consumers should deduplicate using the `X-Webhook-Delivery` header.

## Setup & Environment Variables

Copy `.env.example` to `.env` and configure your values:

| Variable | Default / Example | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://...` | PostgreSQL connection URL |
| `TEST_DATABASE_URL` | `postgresql+psycopg://...` | Isolated PostgreSQL URL for Pytest |
| `DOCKER_DATABASE_URL` | `postgresql+psycopg://...@host.docker.internal:5434/webhook_delivery` | DB URL used by Docker Compose services |
| `SECRET_ENCRYPTION_KEY` | *(Fernet key)* | Fernet key for encrypting subscription secrets at rest |
| `ADMIN_API_KEY` | *(random secret)* | Admin key for `POST /api/v1/clients` |
| `CELERY_BROKER_URL` | `redis://localhost:6379/0` | Redis broker URL |
| `CELERY_RESULT_BACKEND` | `redis://localhost:6379/1` | Redis result backend URL |
| `MAX_DELIVERY_ATTEMPTS` | `5` | Total outbound HTTP attempts (initial + retries; positive integer) |
| `RETRY_BASE_DELAY_SECONDS` | `10` | Initial retry delay in seconds |
| `RETRY_BACKOFF_MULTIPLIER` | `3` | Exponential multiplier (`10s → 30s → 90s → 270s`) |
| `MAX_RETRY_DELAY_SECONDS` | `3600` | Maximum retry delay cap in seconds |
| `DISPATCHER_INTERVAL_SECONDS` | `5` | Celery Beat dispatch interval in seconds |
| `DISPATCHER_BATCH_SIZE` | `50` | Max deliveries claimed per dispatcher tick |
| `PROCESSING_LEASE_SECONDS` | `60` | Lease timeout before stale `processing` jobs are reclaimed |
| `HTTP_CONNECT_TIMEOUT_SECONDS` | `5.0` | HTTPX connect timeout |
| `HTTP_READ_TIMEOUT_SECONDS` | `10.0` | HTTPX read timeout |
| `HTTP_WRITE_TIMEOUT_SECONDS` | `10.0` | HTTPX write timeout |
| `HTTP_POOL_TIMEOUT_SECONDS` | `5.0` | HTTPX pool timeout |
| `MAX_RESPONSE_BODY_BYTES` | `4096` | Max response body bytes stored per attempt |
| `ALLOW_PRIVATE_WEBHOOK_TARGETS` | `false` | Dev/test-only override; keep `false` in production |

## Running Migrations & Services

```bash
# 1. Install dependencies
uv sync

# 2. Apply database migrations
uv run alembic upgrade head

# 3. Start Redis (via Docker Compose; reuses existing PostgreSQL on port 5434)
docker compose up -d redis

# 4. Start FastAPI API, Celery Worker, and Celery Beat locally
uv run uvicorn app.main:app --reload
uv run celery -A app.worker.celery_app worker --loglevel=info
uv run celery -A app.worker.celery_app beat --loglevel=info
```

## Delivery Lifecycle, Retries & Statuses

- **Statuses**: `pending` → `processing` → `succeeded` | `failed` (or back to `pending` with `next_attempt_at` when retryable attempts remain).
- **Retry Policy** (`MAX_DELIVERY_ATTEMPTS=5` by default):
  - `2xx`: Marked `succeeded`.
  - `408`, `429`, `5xx`, network errors, timeouts: Retried with exponential backoff (`10s`, `30s`, `90s`, `270s`, capped at `MAX_RETRY_DELAY_SECONDS`; `429` also respects valid `Retry-After` headers). After the 5th attempt fails, marked permanently `failed`.
  - `3xx` (redirects are not followed), other `4xx`, and pre-flight SSRF/decryption failures: Marked permanently `failed` without retrying. Pre-flight failures before an HTTP request starts do not increment `attempts`.

## Webhook Request Format & HMAC-SHA256 Verification

Outgoing `POST` requests send this JSON envelope:

```json
{
  "id": "event-uuid",
  "type": "order.created",
  "created_at": "2026-12-10T12:00:00+00:00",
  "data": {
    "order_id": "ord_123",
    "amount": 1500,
    "currency": "INR"
  }
}
```

Headers included:
- `Content-Type: application/json`
- `X-Webhook-ID`: Event UUID
- `X-Webhook-Event`: Event type
- `X-Webhook-Delivery`: Delivery UUID (use this for consumer-side deduplication)
- `X-Webhook-Timestamp`: Unix timestamp used in signing
- `X-Webhook-Signature`: `sha256=<hex_digest>`

Signature verification (Python example):

```python
import hashlib, hmac

def verify_signature(secret: str, timestamp: str, raw_body: bytes, header: str) -> bool:
    signed_payload = f"{timestamp}.".encode("utf-8") + raw_body
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"), signed_payload, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, header)
```

## Known Limitations

- **DNS Rebinding**: Delivery-time SSRF protection validates schemes, blocks internal hostnames/IP ranges, resolves DNS via `socket.getaddrinfo()` right before the request, and disables redirects (`follow_redirects=False`). Because standard HTTPX performs its own TCP/TLS connection for HTTPS SNI verification, a narrow TOCTOU DNS-rebinding window remains between pre-request DNS resolution and socket connect unless a custom socket/transport hook is added.

## Running Tests

```bash
uv run pytest -v
```
