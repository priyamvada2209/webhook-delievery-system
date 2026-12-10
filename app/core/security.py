"""Cryptographic and SSRF-protection utilities for webhook subscriptions."""

import hashlib
import hmac
import ipaddress
import secrets
import socket
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from fastapi import status

from app.config import get_settings
from app.core.exceptions import AppError, UnauthorizedError

_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
})

_BLOCKED_HOSTNAME_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
)


def _is_safe_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True only if the IP address is a globally routable unicast address."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_safe_ip(ip.ipv4_mapped)

    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_webhook_url(url: str, *, allow_private_targets: bool = False) -> str:
    """Validate that a webhook URL is safe from SSRF (no internal/private targets).

    Checks scheme, embedded credentials, and—unless ``allow_private_targets`` is
    explicitly enabled for local testing—blocked internal hostnames, IP literals,
    and any IP addresses returned by DNS resolution.
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Webhook URL must use http or https scheme.")

    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Webhook URL must not contain embedded credentials.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("Webhook URL must contain a valid hostname.")

    if allow_private_targets:
        return url

    if hostname in _BLOCKED_HOSTNAMES or any(
        hostname.endswith(suffix) for suffix in _BLOCKED_HOSTNAME_SUFFIXES
    ):
        raise ValueError("Webhook URL cannot target internal or localhost destinations.")

    # Check IP literals directly (handles IPv4, IPv6, and IPv4-mapped IPv6)
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None

    if ip is not None:
        if not _is_safe_ip(ip):
            raise ValueError("Webhook URL cannot target private or reserved IP addresses.")
        return url

    # Resolve domain name and verify all returned IPs are public
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        # Allow transient/offline DNS resolution failures to pass here; at delivery
        # time HTTPX will raise ConnectError if the host remains unresolvable.
        return url

    for _family, _type, _proto, _canonname, sockaddr in addr_info:
        resolved_ip_str = sockaddr[0].split("%")[0]
        resolved_ip = ipaddress.ip_address(resolved_ip_str)
        if not _is_safe_ip(resolved_ip):
            raise ValueError(
                "Webhook URL resolves to a private, loopback, or reserved IP address."
            )

    return url


def generate_webhook_secret() -> str:
    """Generate a cryptographically secure signing secret for a subscription."""
    return f"whsec_{secrets.token_urlsafe(32)}"


def _get_fernet() -> Fernet:
    """Build a Fernet instance from the configured SECRET_ENCRYPTION_KEY."""
    key = get_settings().secret_encryption_key
    try:
        return Fernet(key.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise AppError(
            code="INVALID_ENCRYPTION_KEY",
            message="Configured SECRET_ENCRYPTION_KEY is invalid.",
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        ) from exc


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a plaintext webhook secret for database storage."""
    fernet = _get_fernet()
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a stored webhook secret for internal delivery signing."""
    fernet = _get_fernet()
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise AppError(
            code="SECRET_DECRYPTION_ERROR",
            message="Failed to decrypt stored subscription secret.",
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        ) from exc


def generate_client_api_key() -> str:
    """Generate a high-entropy random API key for a client."""
    return f"whk_{secrets.token_urlsafe(32)}"


def hash_api_key(api_key: str) -> str:
    """Return the SHA-256 hex digest of an API key."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def verify_admin_api_key(provided_key: str | None) -> None:
    """Verify the admin API key using constant-time comparison."""
    expected_key = get_settings().admin_api_key
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        raise UnauthorizedError(
            code="INVALID_ADMIN_API_KEY",
            message="Invalid or missing admin API key.",
        )


def sign_webhook_payload(secret: str, timestamp: int | str, raw_body: bytes) -> str:
    """Generate an HMAC-SHA256 signature header for a serialized webhook body.

    Signing format: ``HMAC_SHA256(secret, f"{timestamp}." + raw_body)``
    Header value format: ``sha256=<hex_digest>``
    """
    prefix = f"{timestamp}.".encode("utf-8")
    digest = hmac.new(
        secret.encode("utf-8"),
        prefix + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    secret: str,
    timestamp: int | str,
    raw_body: bytes,
    signature_header: str,
) -> bool:
    """Verify an incoming webhook signature using constant-time comparison."""
    expected = sign_webhook_payload(secret, timestamp, raw_body)
    return hmac.compare_digest(expected, signature_header)
