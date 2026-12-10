"""Shared structural validators for event types across modules."""


def validate_event_type(value: str) -> str:
    """Validate and normalize a single event type string."""
    stripped = value.strip()
    if not stripped:
        raise ValueError("event_type must be a non-empty, non-whitespace string.")
    return stripped


def validate_event_types_list(value: list[str]) -> list[str]:
    """Validate that event_types is non-empty, has no blank items, and has no duplicates."""
    if not value:
        raise ValueError("event_types must contain at least one event type.")

    normalized: list[str] = []
    seen: set[str] = set()
    for raw_item in value:
        stripped = validate_event_type(raw_item)
        if stripped in seen:
            raise ValueError(f"Duplicate event type '{stripped}' is not allowed.")
        seen.add(stripped)
        normalized.append(stripped)
    return normalized
