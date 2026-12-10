"""Retry policy and exponential backoff calculations for webhook deliveries."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime


def parse_retry_after_seconds(
    retry_after: str | None,
    *,
    now: datetime | None = None,
) -> int | None:
    """Parse an HTTP Retry-After header (integer seconds or HTTP-date) into seconds."""
    if not retry_after:
        return None

    raw = retry_after.strip()
    if not raw:
        return None

    if raw.isdigit():
        return max(0, int(raw))

    try:
        target_dt = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None

    if target_dt.tzinfo is None:
        target_dt = target_dt.replace(tzinfo=UTC)

    reference = now or datetime.now(UTC)
    delta_seconds = int((target_dt - reference).total_seconds())
    return max(0, delta_seconds)


def calculate_retry_delay_seconds(
    attempt_number: int,
    *,
    base_delay: int,
    multiplier: int,
    max_delay: int,
    retry_after_header: str | None = None,
    now: datetime | None = None,
) -> int:
    """Calculate the next retry delay in seconds using exponential backoff.

    With defaults ``base_delay=10`` and ``multiplier=3``:
    - After attempt 1: 10s
    - After attempt 2: 30s
    - After attempt 3: 90s
    - After attempt 4: 270s
    """
    exponent = max(attempt_number - 1, 0)
    backoff_seconds = base_delay * (multiplier ** exponent)

    parsed_retry_after = parse_retry_after_seconds(retry_after_header, now=now)
    if parsed_retry_after is not None:
        backoff_seconds = max(backoff_seconds, parsed_retry_after)

    return min(backoff_seconds, max_delay)


def is_retryable_status_code(status_code: int) -> bool:
    """Return True if an HTTP response status code should trigger a retry."""
    return status_code in {408, 429} or 500 <= status_code < 600


def should_retry(
    attempt_number: int,
    *,
    max_attempts: int,
    retryable: bool,
) -> bool:
    """Determine whether another delivery attempt should be scheduled."""
    return retryable and attempt_number < max_attempts
