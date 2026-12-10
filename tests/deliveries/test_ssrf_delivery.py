"""Tests for delivery-time SSRF protections and pre-flight failure semantics."""

import socket

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.config import get_settings
from app.core.security import validate_webhook_url
from app.deliveries.models import Delivery, DeliveryAttempt, DeliveryStatus
from app.deliveries.service import claim_due_deliveries, execute_delivery
from app.subscriptions.models import Subscription


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://localhost/hook",
        "http://127.0.0.1/hook",
        "http://[::1]/hook",
        "http://10.0.0.1/hook",
        "http://172.16.0.1/hook",
        "http://192.168.1.1/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/hook",
        "http://224.0.0.1/hook",
        "http://metadata.google.internal/computeMetadata/v1/",
        "ftp://example.com/hook",
        "https://user:pass@example.com/hook",
    ],
)
def test_validate_webhook_url_blocks_unsafe_targets(unsafe_url: str) -> None:
    """Delivery-time SSRF validator rejects all internal, reserved, and invalid URLs."""
    with pytest.raises(ValueError):
        validate_webhook_url(unsafe_url, allow_private_targets=False)


def test_preflight_ssrf_failure_does_not_increment_attempts_or_create_attempt_history(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If delivery-time SSRF fails (e.g. DNS rebinding), delivery fails permanently with attempts=0."""
    _, headers = auth_client_and_headers
    sub = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    ).json()

    client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"id": 1}},
        headers=headers,
    )

    claimed = claim_due_deliveries(db_session, batch_size=10)
    delivery_id, claim_token = claimed[0]

    # Simulate DNS rebinding to loopback at delivery time
    def fake_getaddrinfo(*_args: object, **_kwargs: object) -> list[tuple]:
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("127.0.0.1", 443),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    http_called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_client:
        outcome = execute_delivery(
            db_session, delivery_id, claim_token, http_client=mock_client
        )

    assert outcome == "failed_preflight"
    assert http_called is False

    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    assert delivery.status == DeliveryStatus.FAILED.value
    assert delivery.attempts == 0
    assert delivery.completed_at is not None
    assert "SSRF" in (delivery.last_error or "")

    attempts = list(
        db_session.scalars(
            select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery_id)
        ).all()
    )
    assert attempts == []


def test_preflight_secret_decryption_failure_does_not_increment_attempts(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """If secret decryption fails pre-flight, delivery fails permanently without incrementing attempts."""
    _, headers = auth_client_and_headers
    sub = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    ).json()

    # Corrupt stored ciphertext
    db_sub = db_session.get(Subscription, sub["id"])
    assert db_sub is not None
    db_sub.secret = "corrupted-non-fernet-token"
    db_session.commit()

    client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"id": 1}},
        headers=headers,
    )
    claimed = claim_due_deliveries(db_session, batch_size=10)
    delivery_id, claim_token = claimed[0]

    outcome = execute_delivery(db_session, delivery_id, claim_token)
    assert outcome == "failed_preflight"

    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    assert delivery.status == DeliveryStatus.FAILED.value
    assert delivery.attempts == 0
    assert (
        db_session.scalars(
            select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery_id)
        ).all()
        == []
    )


def test_allow_private_webhook_targets_override_for_local_testing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit ALLOW_PRIVATE_WEBHOOK_TARGETS=true permits localhost only when enabled."""
    monkeypatch.setenv("ALLOW_PRIVATE_WEBHOOK_TARGETS", "true")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.allow_private_webhook_targets is True
        assert (
            validate_webhook_url(
                "http://127.0.0.1:9999/hook",
                allow_private_targets=settings.allow_private_webhook_targets,
            )
            == "http://127.0.0.1:9999/hook"
        )
    finally:
        monkeypatch.delenv("ALLOW_PRIVATE_WEBHOOK_TARGETS", raising=False)
        get_settings.cache_clear()
