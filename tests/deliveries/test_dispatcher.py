"""Tests for dispatcher claiming, claim token fencing, enqueue failure, and lease recovery."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.deliveries.models import Delivery, DeliveryStatus
from app.deliveries.service import (
    claim_due_deliveries,
    execute_delivery,
    recover_stale_processing_deliveries,
    release_claim_on_enqueue_failure,
)
from app.worker import tasks


def test_dispatcher_claims_due_deliveries_and_skips_future_ones(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Due pending deliveries are claimed; future next_attempt_at deliveries are skipped."""
    _, headers = auth_client_and_headers
    client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    )
    event_1 = client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"seq": 1}},
        headers=headers,
    ).json()["event_id"]
    event_2 = client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"seq": 2}},
        headers=headers,
    ).json()["event_id"]

    # Push event_2's delivery into the future
    future_delivery = (
        db_session.query(Delivery).filter(Delivery.event_id == event_2).one()
    )
    future_delivery.next_attempt_at = datetime.now(UTC) + timedelta(minutes=10)
    db_session.commit()

    claimed = claim_due_deliveries(db_session, batch_size=10)
    assert len(claimed) == 1
    due_delivery = db_session.query(Delivery).filter(Delivery.event_id == event_1).one()
    assert claimed[0][0] == due_delivery.id
    assert due_delivery.status == DeliveryStatus.PROCESSING.value
    assert due_delivery.claim_token == claimed[0][1]


def test_stale_or_duplicate_claim_token_is_rejected(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Duplicate or stale claim tokens cannot execute a delivery."""
    _, headers = auth_client_and_headers
    client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    )
    client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"seq": 1}},
        headers=headers,
    )

    claimed = claim_due_deliveries(db_session, batch_size=10)
    delivery_id, valid_token = claimed[0]

    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_client:
        # Stale token rejected
        stale_outcome = execute_delivery(
            db_session, delivery_id, uuid4(), http_client=mock_client
        )
        assert stale_outcome == "stale_claim"
        assert called is False

        # Valid token succeeds once
        first_outcome = execute_delivery(
            db_session, delivery_id, valid_token, http_client=mock_client
        )
        assert first_outcome == "succeeded"
        assert called is True

        # Duplicate replay of same token rejected
        replay_outcome = execute_delivery(
            db_session, delivery_id, valid_token, http_client=mock_client
        )
        assert replay_outcome == "stale_claim"


def test_enqueue_failure_releases_claim_back_to_pending(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """If Redis/Celery enqueueing fails, the delivery claim is released back to pending."""
    _, headers = auth_client_and_headers
    client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    )
    client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"seq": 1}},
        headers=headers,
    )

    claimed = claim_due_deliveries(db_session, batch_size=10)
    delivery_id, claim_token = claimed[0]
    release_claim_on_enqueue_failure(db_session, delivery_id, claim_token)

    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    assert delivery.status == DeliveryStatus.PENDING.value
    assert delivery.claim_token is None
    assert delivery.processing_started_at is None


def test_stale_processing_deliveries_are_recovered(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Deliveries stuck in processing past the lease timeout are reclaimed."""
    _, headers = auth_client_and_headers
    client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    )
    client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"seq": 1}},
        headers=headers,
    )

    claimed = claim_due_deliveries(db_session, batch_size=10)
    delivery_id, _ = claimed[0]
    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    delivery.processing_started_at = datetime.now(UTC) - timedelta(seconds=120)
    db_session.commit()

    recovered = recover_stale_processing_deliveries(db_session, lease_seconds=60)
    assert recovered == 1

    db_session.refresh(delivery)
    assert delivery.status == DeliveryStatus.PENDING.value
    assert delivery.claim_token is None
    assert delivery.processing_started_at is None


def test_stale_processing_delivery_at_max_attempts_transitions_to_failed(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Stale processing deliveries that already reached max_delivery_attempts become failed."""
    _, headers = auth_client_and_headers
    client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    )
    client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"seq": 1}},
        headers=headers,
    )

    claimed = claim_due_deliveries(db_session, batch_size=10)
    delivery_id, _ = claimed[0]
    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    delivery.attempts = 5
    delivery.processing_started_at = datetime.now(UTC) - timedelta(seconds=120)
    db_session.commit()

    recovered = recover_stale_processing_deliveries(db_session, lease_seconds=60)
    assert recovered == 1

    db_session.refresh(delivery)
    assert delivery.status == DeliveryStatus.FAILED.value
    assert delivery.completed_at is not None
    assert delivery.claim_token is None


def test_reclaimed_delivery_mid_http_request_does_not_overwrite_newer_state(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """If lease recovery reclaims a delivery during HTTP I/O, Phase 3 exits with stale_claim."""
    from tests.conftest import TestingSessionLocal

    _, headers = auth_client_and_headers
    client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    )
    client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"seq": 1}},
        headers=headers,
    )

    claimed = claim_due_deliveries(db_session, batch_size=10)
    delivery_id, claim_token = claimed[0]

    def slow_handler(_request: httpx.Request) -> httpx.Response:
        # Simulate another dispatcher recovering the lease while HTTP I/O is in flight
        with TestingSessionLocal() as other_db:
            d = other_db.get(Delivery, delivery_id)
            assert d is not None
            d.processing_started_at = datetime.now(UTC) - timedelta(seconds=120)
            other_db.commit()
            recover_stale_processing_deliveries(other_db, lease_seconds=60)
        return httpx.Response(200, text="ok")

    with httpx.Client(transport=httpx.MockTransport(slow_handler)) as mock_client:
        outcome = execute_delivery(
            db_session, delivery_id, claim_token, http_client=mock_client
        )

    assert outcome == "stale_claim"
    db_session.expire_all()
    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    assert delivery.status == DeliveryStatus.PENDING.value
    assert delivery.claim_token is None
