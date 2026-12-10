"""Tests for POST /api/v1/events ingestion and pending delivery creation."""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.deliveries.models import Delivery, DeliveryStatus
from app.events.models import Event
from app.events.schemas import EventCreate
from app.events.service import ingest_event


def test_ingest_event_creates_pending_deliveries_for_matching_active_subs(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    second_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Event ingestion creates pending deliveries only for matching active subs of the authenticated client."""
    client_a, headers_a = auth_client_and_headers
    _, headers_b = second_client_and_headers

    # Two matching active subscriptions for Client A
    sub_a1 = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/a1",
            "event_types": ["order.created", "order.updated"],
        },
        headers=headers_a,
    ).json()
    sub_a2 = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/a2",
            "event_types": ["order.created"],
        },
        headers=headers_a,
    ).json()

    # Non-matching event type for Client A
    client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/a3",
            "event_types": ["invoice.paid"],
        },
        headers=headers_a,
    )

    # Inactive matching subscription for Client A
    sub_a_inactive = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/a-inactive",
            "event_types": ["order.created"],
        },
        headers=headers_a,
    ).json()
    client.patch(
        f"/api/v1/subscriptions/{sub_a_inactive['id']}",
        json={"is_active": False},
        headers=headers_a,
    )

    # Matching active subscription belonging to Client B (must be ignored)
    client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/b1",
            "event_types": ["order.created"],
        },
        headers=headers_b,
    )

    response = client.post(
        "/api/v1/events",
        json={
            "event_type": "order.created",
            "payload": {"order_id": "ord_123", "amount": 1500, "currency": "INR"},
        },
        headers=headers_a,
    )

    assert response.status_code == 202
    body = response.json()
    event_id = UUID(body["event_id"])
    assert body["event_type"] == "order.created"
    assert body["deliveries_created"] == 2
    assert body["message"] == "Event accepted for processing"

    # Verify Event persisted with authenticated client_id
    db_event = db_session.get(Event, event_id)
    assert db_event is not None
    assert db_event.client_id == client_a.id
    assert db_event.event_type == "order.created"
    assert db_event.payload == {"order_id": "ord_123", "amount": 1500, "currency": "INR"}

    # Verify Delivery records created in pending state
    deliveries = list(
        db_session.scalars(select(Delivery).where(Delivery.event_id == event_id)).all()
    )
    assert len(deliveries) == 2
    assert {str(d.subscription_id) for d in deliveries} == {sub_a1["id"], sub_a2["id"]}
    for delivery in deliveries:
        assert delivery.status == DeliveryStatus.PENDING.value
        assert delivery.attempts == 0
        assert delivery.next_attempt_at is None
        assert delivery.last_attempt_at is None


def test_ingest_event_with_no_matching_subscriptions_still_persists(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """An event with zero matching subscriptions is still saved with deliveries_created=0."""
    client_a, headers_a = auth_client_and_headers

    response = client.post(
        "/api/v1/events",
        json={
            "event_type": "custom:unsubscribed.event",
            "payload": {"hello": "world"},
        },
        headers=headers_a,
    )

    assert response.status_code == 202
    body = response.json()
    assert body["deliveries_created"] == 0

    event_id = UUID(body["event_id"])
    db_event = db_session.get(Event, event_id)
    assert db_event is not None
    assert db_event.client_id == client_a.id
    assert (
        db_session.scalars(
            select(Delivery).where(Delivery.event_id == event_id)
        ).all()
        == []
    )


def test_ingest_event_requires_auth_and_validates_event_type(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Unauthenticated requests return 401; blank event_type returns 422."""
    unauth = client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {}},
    )
    assert unauth.status_code == 401

    for bad_type in ["", "   "]:
        invalid = client.post(
            "/api/v1/events",
            json={"event_type": bad_type, "payload": {}},
            headers=client_headers,
        )
        assert invalid.status_code == 422


def test_ingest_event_is_atomic_on_delivery_failure(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If delivery creation fails, the Event insert is rolled back atomically."""
    client_a, headers_a = auth_client_and_headers
    sub_resp = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/atomic", "event_types": ["order.created"]},
        headers=headers_a,
    )
    assert sub_resp.status_code == 201

    def fail_add_all(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Simulated delivery persistence failure")

    monkeypatch.setattr(db_session, "add_all", fail_add_all)

    with pytest.raises(RuntimeError, match="Simulated delivery persistence failure"):
        ingest_event(
            db_session,
            client_a.id,
            EventCreate(event_type="order.created", payload={"id": 1}),
        )

    assert db_session.scalars(select(Event)).all() == []
    assert db_session.scalars(select(Delivery)).all() == []


def test_duplicate_event_subscription_delivery_prevented_by_db_constraint(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """The unique constraint on (event_id, subscription_id) rejects duplicate deliveries."""
    client_a, headers_a = auth_client_and_headers
    sub = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/dup", "event_types": ["order.created"]},
        headers=headers_a,
    ).json()
    sub_id = UUID(sub["id"])

    resp = client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"id": 1}},
        headers=headers_a,
    )
    event_id = UUID(resp.json()["event_id"])

    duplicate = Delivery(
        event_id=event_id,
        subscription_id=sub_id,
        status=DeliveryStatus.PENDING.value,
        attempts=0,
    )
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
