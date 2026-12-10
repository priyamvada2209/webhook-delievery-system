"""Tests for HMAC-SHA256 webhook signing and verification."""

import hashlib
import hmac

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.core.security import sign_webhook_payload, verify_webhook_signature
from app.deliveries.models import Delivery
from app.deliveries.service import claim_due_deliveries, execute_delivery


def test_sign_and_verify_webhook_payload() -> None:
    """Signature matches HMAC_SHA256(secret, timestamp + '.' + raw_body) and verifies in constant time."""
    secret = "whsec_test_signing_secret"
    timestamp = "1700000000"
    raw_body = b'{"id":"evt_1","type":"order.created","data":{"ok":true}}'

    expected_hex = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("utf-8") + raw_body,
        hashlib.sha256,
    ).hexdigest()

    signature = sign_webhook_payload(secret, timestamp, raw_body)
    assert signature == f"sha256={expected_hex}"
    assert verify_webhook_signature(secret, timestamp, raw_body, signature) is True
    assert verify_webhook_signature(secret, timestamp, b"{}", signature) is False
    assert verify_webhook_signature("wrong_secret", timestamp, raw_body, signature) is False


def test_execute_delivery_signs_exact_sent_bytes_with_decrypted_secret(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> None:
    """execute_delivery sends and signs the exact same bytes using the decrypted subscription secret."""
    _, headers = auth_client_and_headers
    sub_resp = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/hook", "event_types": ["order.created"]},
        headers=headers,
    )
    assert sub_resp.status_code == 201
    plaintext_secret = sub_resp.json()["secret"]

    event_resp = client.post(
        "/api/v1/events",
        json={"event_type": "order.created", "payload": {"order_id": "ord_1"}},
        headers=headers,
    )
    assert event_resp.status_code == 202

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content
        captured["headers"] = dict(request.headers)
        return httpx.Response(200, text="ok")

    claimed = claim_due_deliveries(db_session, batch_size=10)
    assert len(claimed) == 1
    delivery_id, claim_token = claimed[0]

    with httpx.Client(transport=httpx.MockTransport(handler)) as mock_client:
        outcome = execute_delivery(db_session, delivery_id, claim_token, http_client=mock_client)

    assert outcome == "succeeded"
    sent_headers = captured["headers"]
    sent_body = captured["body"]
    assert isinstance(sent_headers, dict)
    assert isinstance(sent_body, bytes)

    assert verify_webhook_signature(
        plaintext_secret,
        sent_headers["x-webhook-timestamp"],
        sent_body,
        sent_headers["x-webhook-signature"],
    )
    delivery = db_session.scalar(select(Delivery).where(Delivery.id == delivery_id))
    assert delivery is not None
    assert delivery.attempts == 1
