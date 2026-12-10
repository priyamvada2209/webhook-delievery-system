"""Core delivery claiming, lease recovery, and HTTPX execution service."""

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.clients.models import Client  # noqa: F401
from app.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.security import decrypt_secret, sign_webhook_payload, validate_webhook_url
from app.deliveries.models import Delivery, DeliveryAttempt, DeliveryStatus
from app.deliveries.retry import (
    calculate_retry_delay_seconds,
    is_retryable_status_code,
    should_retry,
)
from app.events.models import Event
from app.subscriptions.models import Subscription

logger = get_logger(__name__)


def claim_due_deliveries(
    db: Session,
    batch_size: int,
    *,
    now: datetime | None = None,
) -> list[tuple[UUID, UUID]]:
    """Atomically claim a batch of due pending deliveries using SKIP LOCKED."""
    current_time = now or datetime.now(UTC)
    stmt = (
        select(Delivery)
        .where(
            Delivery.status == DeliveryStatus.PENDING.value,
            or_(
                Delivery.next_attempt_at.is_(None),
                Delivery.next_attempt_at <= current_time,
            ),
        )
        .order_by(Delivery.created_at.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    deliveries = list(db.scalars(stmt).all())
    if not deliveries:
        return []

    claimed: list[tuple[UUID, UUID]] = []
    for delivery in deliveries:
        token = uuid.uuid4()
        delivery.status = DeliveryStatus.PROCESSING.value
        delivery.processing_started_at = current_time
        delivery.claim_token = token
        claimed.append((delivery.id, token))

    db.commit()
    logger.info("Claimed %d due deliveries for dispatch", len(claimed))
    return claimed


def release_claim_on_enqueue_failure(
    db: Session,
    delivery_id: UUID,
    claim_token: UUID,
) -> None:
    """Release a claimed delivery back to pending if broker enqueueing fails."""
    stmt = (
        select(Delivery)
        .where(
            Delivery.id == delivery_id,
            Delivery.status == DeliveryStatus.PROCESSING.value,
            Delivery.claim_token == claim_token,
        )
        .with_for_update()
    )
    delivery = db.scalar(stmt)
    if delivery is None:
        return

    delivery.status = DeliveryStatus.PENDING.value
    delivery.processing_started_at = None
    delivery.claim_token = None
    db.commit()
    logger.warning("Released claim for delivery id=%s after enqueue failure", delivery_id)


def recover_stale_processing_deliveries(
    db: Session,
    lease_seconds: int,
    *,
    now: datetime | None = None,
) -> int:
    """Reclaim deliveries stuck in processing beyond the configured lease timeout."""
    settings = get_settings()
    current_time = now or datetime.now(UTC)
    cutoff = current_time - timedelta(seconds=lease_seconds)

    stmt = (
        select(Delivery)
        .where(
            Delivery.status == DeliveryStatus.PROCESSING.value,
            Delivery.processing_started_at <= cutoff,
        )
        .with_for_update(skip_locked=True)
    )
    stale_deliveries = list(db.scalars(stmt).all())
    if not stale_deliveries:
        return 0

    for delivery in stale_deliveries:
        delivery.processing_started_at = None
        delivery.claim_token = None
        if delivery.attempts >= settings.max_delivery_attempts:
            delivery.status = DeliveryStatus.FAILED.value
            delivery.completed_at = current_time
            delivery.last_error = "Processing lease expired after reaching max attempts."
        else:
            delivery.status = DeliveryStatus.PENDING.value
            delivery.next_attempt_at = current_time
            delivery.last_error = "Processing lease expired; delivery reclaimed."

    db.commit()
    logger.warning("Recovered %d stale processing deliveries", len(stale_deliveries))
    return len(stale_deliveries)


def _build_webhook_payload_bytes(event: Event) -> bytes:
    """Serialize the webhook event envelope into UTF-8 JSON bytes once."""
    envelope = {
        "id": str(event.id),
        "type": event.event_type,
        "created_at": event.created_at.isoformat(),
        "data": event.payload,
    }
    return json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _read_bounded_response_body(
    response: httpx.Response,
    max_bytes: int,
) -> str:
    """Read at most ``max_bytes`` from a streaming HTTPX response."""
    chunks: list[bytes] = []
    total_read = 0
    truncated = False

    for chunk in response.iter_bytes():
        if total_read >= max_bytes:
            truncated = True
            break
        remaining = max_bytes - total_read
        if len(chunk) > remaining:
            chunks.append(chunk[:remaining])
            total_read += remaining
            truncated = True
            break
        chunks.append(chunk)
        total_read += len(chunk)

    text = b"".join(chunks).decode("utf-8", errors="replace")
    if truncated:
        return f"{text}...[truncated]"
    return text


def _mark_preflight_failure(
    db: Session,
    delivery: Delivery,
    error_message: str,
    completed_at: datetime,
) -> None:
    """Mark a delivery permanently failed before any outbound HTTP request is initiated."""
    delivery.status = DeliveryStatus.FAILED.value
    delivery.completed_at = completed_at
    delivery.processing_started_at = None
    delivery.claim_token = None
    delivery.last_error = error_message
    db.commit()


def execute_delivery(
    db: Session,
    delivery_id: UUID,
    claim_token: UUID,
    *,
    http_client: httpx.Client | None = None,
) -> str:
    """Execute a claimed webhook delivery, record attempt history, and schedule retries."""
    settings = get_settings()

    stmt = (
        select(Delivery)
        .where(
            Delivery.id == delivery_id,
            Delivery.status == DeliveryStatus.PROCESSING.value,
            Delivery.claim_token == claim_token,
        )
        .with_for_update()
    )
    delivery = db.scalar(stmt)
    if delivery is None:
        logger.warning(
            "Skipping stale or unclaimed delivery id=%s claim_token=%s",
            delivery_id,
            claim_token,
        )
        return "stale_claim"

    event = db.get(Event, delivery.event_id)
    subscription = db.get(Subscription, delivery.subscription_id)

    # Pre-flight check 1: Event and Subscription existence & same-client ownership
    if event is None or subscription is None:
        _mark_preflight_failure(
            db, delivery, "Associated event or subscription no longer exists.", datetime.now(UTC)
        )
        return "failed_preflight"

    if event.client_id != subscription.client_id:
        _mark_preflight_failure(
            db, delivery, "Cross-client delivery rejected.", datetime.now(UTC)
        )
        return "failed_preflight"

    # Pre-flight check 2: Decrypt subscription secret in memory
    try:
        plaintext_secret = decrypt_secret(subscription.secret)
    except AppError as exc:
        _mark_preflight_failure(db, delivery, exc.message, datetime.now(UTC))
        return "failed_preflight"

    # Pre-flight check 3: Delivery-time SSRF validation
    try:
        validate_webhook_url(
            subscription.url,
            allow_private_targets=settings.allow_private_webhook_targets,
        )
    except ValueError as exc:
        _mark_preflight_failure(
            db,
            delivery,
            f"SSRF validation rejected destination: {exc}",
            datetime.now(UTC),
        )
        return "failed_preflight"

    # Serialize body once and sign those exact bytes
    raw_body = _build_webhook_payload_bytes(event)
    timestamp = str(int(time.time()))
    signature = sign_webhook_payload(plaintext_secret, timestamp, raw_body)
    headers = {
        "Content-Type": "application/json",
        "X-Webhook-ID": str(event.id),
        "X-Webhook-Event": event.event_type,
        "X-Webhook-Delivery": str(delivery.id),
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Signature": signature,
    }

    # Pre-flight checks passed: record actual outbound attempt start and release lock
    # before performing external HTTP I/O.
    started_at = datetime.now(UTC)
    delivery.attempts += 1
    attempt_number = delivery.attempts
    delivery.last_attempt_at = started_at
    target_url = subscription.url
    db.commit()

    response_status_code: int | None = None
    response_body: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    retry_after_header: str | None = None
    succeeded = False
    retryable = False

    timeout = httpx.Timeout(
        connect=settings.http_connect_timeout_seconds,
        read=settings.http_read_timeout_seconds,
        write=settings.http_write_timeout_seconds,
        pool=settings.http_pool_timeout_seconds,
    )

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        with client.stream(
            "POST",
            target_url,
            content=raw_body,
            headers=headers,
            follow_redirects=False,
        ) as response:
            response_status_code = response.status_code
            response_body = _read_bounded_response_body(
                response, settings.max_response_body_bytes
            )
            retry_after_header = response.headers.get("Retry-After")

            if 200 <= response_status_code < 300:
                succeeded = True
            elif 300 <= response_status_code < 400:
                error_type = "RedirectNotFollowed"
                error_message = (
                    f"Redirect response HTTP {response_status_code} was not followed."
                )
                retryable = False
            elif is_retryable_status_code(response_status_code):
                error_type = "RetryableHTTPStatus"
                error_message = f"Target returned HTTP {response_status_code}."
                retryable = True
            else:
                error_type = "PermanentHTTPStatus"
                error_message = f"Target returned HTTP {response_status_code}."
                retryable = False
    except httpx.TimeoutException as exc:
        error_type = type(exc).__name__
        error_message = str(exc) or "HTTP request timed out."
        retryable = True
    except httpx.RequestError as exc:
        error_type = type(exc).__name__
        error_message = str(exc) or "HTTP request failed."
        retryable = True
    finally:
        if owns_client:
            client.close()

    completed_at = datetime.now(UTC)
    duration_ms = max(0, int((completed_at - started_at).total_seconds() * 1000))

    # Phase 3: Re-acquire row lock and verify claim_token is still valid before persisting outcome.
    delivery = db.scalar(stmt)
    if delivery is None:
        logger.warning(
            "Skipping completion update for reclaimed delivery id=%s claim_token=%s",
            delivery_id,
            claim_token,
        )
        return "stale_claim"

    attempt_record = DeliveryAttempt(
        delivery_id=delivery.id,
        attempt_number=attempt_number,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        response_status_code=response_status_code,
        response_body=response_body,
        error_type=error_type,
        error_message=error_message,
        succeeded=succeeded,
    )
    db.add(attempt_record)

    delivery.response_status_code = response_status_code
    delivery.processing_started_at = None
    delivery.claim_token = None

    if succeeded:
        delivery.status = DeliveryStatus.SUCCEEDED.value
        delivery.completed_at = completed_at
        delivery.next_attempt_at = None
        delivery.last_error = None
        outcome = "succeeded"
    elif should_retry(
        attempt_number,
        max_attempts=settings.max_delivery_attempts,
        retryable=retryable,
    ):
        delay_seconds = calculate_retry_delay_seconds(
            attempt_number,
            base_delay=settings.retry_base_delay_seconds,
            multiplier=settings.retry_backoff_multiplier,
            max_delay=settings.max_retry_delay_seconds,
            retry_after_header=retry_after_header,
            now=completed_at,
        )
        delivery.status = DeliveryStatus.PENDING.value
        delivery.next_attempt_at = completed_at + timedelta(seconds=delay_seconds)
        delivery.last_error = error_message
        outcome = "retry_scheduled"
    else:
        delivery.status = DeliveryStatus.FAILED.value
        delivery.completed_at = completed_at
        delivery.next_attempt_at = None
        delivery.last_error = error_message
        outcome = "failed"

    db.commit()
    logger.info(
        "Executed delivery id=%s attempt=%d outcome=%s status_code=%s",
        delivery.id,
        attempt_number,
        outcome,
        response_status_code,
    )
    return outcome
