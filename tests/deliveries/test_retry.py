"""Tests for exponential backoff retry policy and MAX_DELIVERY_ATTEMPTS configuration."""

from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.config import get_settings
from app.deliveries.models import Delivery, DeliveryStatus
from app.deliveries.retry import calculate_retry_delay_seconds, should_retry
from app.deliveries.service import claim_due_deliveries, execute_delivery


def test_exponential_backoff_progression() -> None:
    """Default progression produces 10s, 30s, 90s, 270s and respects max_delay."""
    delays = [
        calculate_retry_delay_seconds(
            attempt,
            base_delay=10,
            multiplier=3,
            max_delay=3600,
        )
        for attempt in (1, 2, 3, 4)
    ]
    assert delays == [10, 30, 90, 270]

    capped = calculate_retry_delay_seconds(
        5,
        base_delay=10,
        multiplier=3,
        max_delay=500,
    )
    assert capped == 500


def test_retry_after_header_respected_up_to_max_delay() -> None:
    """Valid Retry-After header increases delay up to max_delay."""
    delay = calculate_retry_delay_seconds(
        1,
        base_delay=10,
        multiplier=3,
        max_delay=120,
        retry_after_header="45",
        now=datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC),
    )
    assert delay == 45

    capped_delay = calculate_retry_delay_seconds(
        1,
        base_delay=10,
        multiplier=3,
        max_delay=120,
        retry_after_header="999",
    )
    assert capped_delay == 120


def test_should_retry_checks_max_attempts_and_retryable() -> None:
    """should_retry stops at max_attempts and never retries non-retryable errors."""
    assert should_retry(1, max_attempts=5, retryable=True) is True
    assert should_retry(4, max_attempts=5, retryable=True) is True
    assert should_retry(5, max_attempts=5, retryable=True) is False
    assert should_retry(1, max_attempts=5, retryable=False) is False


def test_changing_max_delivery_attempts_env_changes_terminal_behavior(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing MAX_DELIVERY_ATTEMPTS dynamically changes when a delivery becomes permanently failed."""
    monkeypatch.setenv("MAX_DELIVERY_ATTEMPTS", "2")
    get_settings.cache_clear()
    try:
        _, headers = auth_client_and_headers
        client.post(
            "/api/v1/subscriptions",
            json={"url": "https://example.com/hook", "event_types": ["order.created"]},
            headers=headers,
        )
        event_id = client.post(
            "/api/v1/events",
            json={"event_type": "order.created", "payload": {"id": 1}},
            headers=headers,
        ).json()["event_id"]

        def fail_500(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="server error")

        with httpx.Client(transport=httpx.MockTransport(fail_500)) as mock_client:
            # Attempt 1 -> retry_scheduled (pending)
            claimed_1 = claim_due_deliveries(db_session, batch_size=10)
            assert len(claimed_1) == 1
            outcome_1 = execute_delivery(
                db_session, claimed_1[0][0], claimed_1[0][1], http_client=mock_client
            )
            assert outcome_1 == "retry_scheduled"

            delivery = db_session.get(Delivery, claimed_1[0][0])
            assert delivery is not None
            assert delivery.status == DeliveryStatus.PENDING.value
            assert delivery.attempts == 1

            # Make due immediately and run Attempt 2 -> permanently failed
            delivery.next_attempt_at = datetime.now(UTC)
            db_session.commit()

            claimed_2 = claim_due_deliveries(db_session, batch_size=10)
            assert len(claimed_2) == 1
            outcome_2 = execute_delivery(
                db_session, claimed_2[0][0], claimed_2[0][1], http_client=mock_client
            )
            assert outcome_2 == "failed"

            db_session.refresh(delivery)
            assert delivery.status == DeliveryStatus.FAILED.value
            assert delivery.attempts == 2
            assert delivery.completed_at is not None
    finally:
        monkeypatch.delenv("MAX_DELIVERY_ATTEMPTS", raising=False)
        get_settings.cache_clear()
