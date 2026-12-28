"""Narrow optional values and heterogeneous tool replies at assertion boundaries."""

from typing import Any, TypeVar

T = TypeVar("T")


def present(value: T | None) -> T:
    """Require a result before inspecting its fields."""
    assert value is not None

    return value


def record(value: object) -> dict[str, Any]:  # type: ignore[explicit-any]
    """Require a JSON object and leave individual fields to the calling assertions."""
    assert isinstance(value, dict) and all(isinstance(k, str) for k in value)

    return value


def records(value: object) -> list[dict[str, Any]]:  # type: ignore[explicit-any]
    """Check that a response contains an array of JSON objects."""
    assert isinstance(value, list)

    return [record(item) for item in value]
