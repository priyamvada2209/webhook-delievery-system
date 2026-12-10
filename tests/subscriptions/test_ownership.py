"""Tests for multi-tenant subscription ownership isolation."""

from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.subscriptions.models import Subscription


def test_client_can_create_and_list_only_own_subscriptions(
    client: TestClient,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    second_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Client A and Client B each see only their own subscriptions in LIST."""
    _, headers_a = auth_client_and_headers
    _, headers_b = second_client_and_headers

    sub_a = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/a", "event_types": ["order.created"]},
        headers=headers_a,
    )
    sub_b = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/b", "event_types": ["order.created"]},
        headers=headers_b,
    )
    assert sub_a.status_code == 201
    assert sub_b.status_code == 201

    list_a = client.get("/api/v1/subscriptions", headers=headers_a).json()
    list_b = client.get("/api/v1/subscriptions", headers=headers_b).json()

    assert [item["id"] for item in list_a] == [sub_a.json()["id"]]
    assert [item["id"] for item in list_b] == [sub_b.json()["id"]]


def test_client_cannot_get_update_or_delete_another_clients_subscription(
    client: TestClient,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    second_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Client A receives 404 when attempting GET, PATCH, or DELETE on Client B's subscription."""
    _, headers_a = auth_client_and_headers
    _, headers_b = second_client_and_headers

    sub_b = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/b", "event_types": ["order.created"]},
        headers=headers_b,
    ).json()
    sub_b_id = sub_b["id"]

    assert (
        client.get(f"/api/v1/subscriptions/{sub_b_id}", headers=headers_a).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/subscriptions/{sub_b_id}",
            json={"is_active": False},
            headers=headers_a,
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/subscriptions/{sub_b_id}", headers=headers_a
        ).status_code
        == 404
    )

    # Confirm Client B's subscription is completely untouched
    still_there = client.get(f"/api/v1/subscriptions/{sub_b_id}", headers=headers_b)
    assert still_there.status_code == 200
    assert still_there.json()["is_active"] is True


def test_client_id_cannot_be_spoofed_in_request_body(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    second_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """Supplying another client's ID in the request body does not transfer ownership."""
    client_a, headers_a = auth_client_and_headers
    client_b, _ = second_client_and_headers

    response = client.post(
        "/api/v1/subscriptions",
        json={
            "client_id": str(client_b.id),
            "url": "https://example.com/spoof",
            "event_types": ["order.created"],
        },
        headers=headers_a,
    )
    assert response.status_code == 201
    sub_id = UUID(response.json()["id"])

    db_sub = db_session.get(Subscription, sub_id)
    assert db_sub is not None
    assert db_sub.client_id == client_a.id
    assert db_sub.client_id != client_b.id
