"""Tests for POST /api/v1/clients provisioning."""

from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.core.security import hash_api_key


def test_create_client_success_stores_sha256_hash(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
) -> None:
    """Admin can provision a client; plaintext key is returned once and only its SHA-256 hash is stored."""
    response = client.post(
        "/api/v1/clients",
        json={"name": "Store A"},
        headers=admin_headers,
    )

    assert response.status_code == 201
    data = response.json()
    client_id = UUID(data["id"])
    assert data["name"] == "Store A"
    assert data["api_key"].startswith("whk_")
    assert len(data["api_key"]) > 20
    assert data["message"] == "Save this API key. It will not be shown again."

    db_client = db_session.get(Client, client_id)
    assert db_client is not None
    assert db_client.name == "Store A"
    assert db_client.is_active is True
    assert db_client.api_key_hash != data["api_key"]
    assert db_client.api_key_hash == hash_api_key(data["api_key"])


def test_create_client_requires_valid_admin_key(client: TestClient) -> None:
    """Missing or invalid X-Admin-API-Key returns 401."""
    missing_resp = client.post("/api/v1/clients", json={"name": "Store A"})
    assert missing_resp.status_code == 401

    invalid_resp = client.post(
        "/api/v1/clients",
        json={"name": "Store A"},
        headers={"X-Admin-API-Key": "wrong-admin-key"},
    )
    assert invalid_resp.status_code == 401


def test_create_client_rejects_blank_name(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    """Empty or whitespace-only client name returns 422."""
    for bad_name in ["", "   "]:
        response = client.post(
            "/api/v1/clients",
            json={"name": bad_name},
            headers=admin_headers,
        )
        assert response.status_code == 422
