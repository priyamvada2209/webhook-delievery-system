"""Tests for HTTPX delivery execution, status classification, and DeliveryAttempt history."""

from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.deliveries.models import Delivery, DeliveryAttempt, DeliveryStatus
from app.deliveries.service import claim_due_deliveries, execute_delivery


def _setup_claimed_delivery(
    client: TestClient,
    db_session: Session,
    headers: dict[str, str],
) -> tuple[Delivery, tuple]:
    """Create a subscription + event and claim the resulting delivery."""
    client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    )
    client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"id": 1}},
        headers=headers,
    )
    claimed = claim_due_deliveries(db_session, batch_size=10)
    assert len(claimed) == 1
    delivery = db_session.get(Delivery, claimed[0][0])
    assert delivery is not None
    return delivery, claimed[0]


@pytest.mark.parametrize(
    ("status_code", "expected_outcome", "expected_status"),
    [
        (200, "succeeded", DeliveryStatus.SUCCEEDED.value),
        (204, "succeeded", DeliveryStatus.SUCCEEDED.value),
        (400, "failed", DeliveryStatus.FAILED.value),
        (404, "failed", DeliveryStatus.FAILED.value),
        (302, "failed", DeliveryStatus.FAILED.value),
        (408, "retry_scheduled", DeliveryStatus.PENDING.value),
        (429, "retry_scheduled", DeliveryStatus.PENDING.value),
        (500, "retry_scheduled", DeliveryStatus.PENDING.value),
        (503, "retry_scheduled", DeliveryStatus.PENDING.value),
    ],
)
def test_http_status_handling_and_attempt_history(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    status_code: int,
    expected_outcome: str,
    expected_status: str,
) -> None:
    """HTTP statuses map accurately to succeeded, retry_scheduled, or permanent failed."""
    _, headers = auth_client_and_headers
    delivery, (delivery_id, claim_token) = _setup_claimed_delivery(
        client, db_session, headers
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        resp_headers = {"Retry-After": "30"} if status_code == 429 else {}
        if status_code == 302:
            resp_headers["Location"] = "http://127.0.0.1/evil"
        return httpx.Response(status_code, text="response payload", headers=resp_headers)

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_client:
        outcome = execute_delivery(
            db_session, delivery_id, claim_token, http_client=mock_client
        )

    assert outcome == expected_outcome
    db_session.refresh(delivery)
    assert delivery.status == expected_status
    assert delivery.attempts == 1
    assert delivery.response_status_code == status_code

    attempts = list(
        db_session.scalars(
            select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery_id)
        ).all()
    )
    assert len(attempts) == 1
    assert attempts[0].attempt_number == 1
    assert attempts[0].response_status_code == status_code
    assert attempts[0].succeeded is (200 <= status_code < 300)


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda req: httpx.ConnectError("connection refused", request=req),
        lambda req: httpx.ReadTimeout("read timed out", request=req),
    ],
)
def test_network_error_and_timeout_schedule_retry_and_record_attempt(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    exc_factory: object,
) -> None:
    """Connection errors and timeouts schedule a retry and record attempt details."""
    _, headers = auth_client_and_headers
    delivery, (delivery_id, claim_token) = _setup_claimed_delivery(
        client, db_session, headers
    )

    def handler(request: httpx.Request) -> httpx.Response:
        raise exc_factory(request)  # type: ignore[operator]

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_client:
        outcome = execute_delivery(
            db_session, delivery_id, claim_token, http_client=mock_client
        )

    assert outcome == "retry_scheduled"
    db_session.refresh(delivery)
    assert delivery.status == DeliveryStatus.PENDING.value
    assert delivery.attempts == 1
    assert delivery.next_attempt_at is not None

    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery_id)
    )
    assert attempt is not None
    assert attempt.succeeded is False
    assert attempt.response_status_code is None
    assert attempt.error_type is not None


def test_response_body_is_bounded_to_configured_limit(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Large response bodies are truncated to MAX_RESPONSE_BODY_BYTES."""
    _, headers = auth_client_and_headers
    _, (delivery_id, claim_token) = _setup_claimed_delivery(
        client, db_session, headers
    )

    huge_body = "x" * 20000

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=huge_body)

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_client:
        execute_delivery(db_session, delivery_id, claim_token, http_client=mock_client)

    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery_id)
    )
    assert attempt is not None
    assert attempt.response_body is not None
    assert attempt.response_body.endswith("...[truncated]")
    assert len(attempt.response_body) < 4200


def test_duplicate_delivery_attempt_number_rejected_by_db_constraint(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Unique constraint on (delivery_id, attempt_number) rejects duplicate attempt records."""
    _, headers = auth_client_and_headers
    _, (delivery_id, claim_token) = _setup_claimed_delivery(
        client, db_session, headers
    )

    with httpx.Client(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, text="ok"))
    ) as mock_client:
        execute_delivery(db_session, delivery_id, claim_token, http_client=mock_client)

    now = datetime.now(UTC)
    duplicate = DeliveryAttempt(
        delivery_id=delivery_id,
        attempt_number=1,
        started_at=now,
        completed_at=now,
        duration_ms=1,
        response_status_code=200,
        succeeded=True,
    )
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
