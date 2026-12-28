"""A net gain alone must never pass a comparison."""

from __future__ import annotations

import pytest

from .report import Row, compare, split_decisions


def test_keeps_successes_even_when_total_goes_up() -> None:
    """Retain individual successes when aggregate counts change."""
    old: list[Row] = [
        {"case": n, "grade": g} for n, g in enumerate(["exact", "deferred", "deferred"])
    ]
    new: list[Row] = [{"case": n, "grade": g} for n, g in enumerate(["deferred", "exact", "exact"])]

    with pytest.raises(ValueError, match="Lost success"):
        compare(old, new, ("case",))


def test_checks_observations_and_order() -> None:
    """Require the expected observations in the order the user requested."""
    original: Row = {"request": "read", "initial": "A", "grade": "exact", "selection": "A"}
    changes: tuple[Row, ...] = (
        {"initial": "B"},
        {"request": "write"},
        {"selection": "B"},
        {"grade": "wrong"},
    )

    for change in changes:
        with pytest.raises(ValueError):
            compare([original], [{**original, **change}], ("request", "initial"))

    with pytest.raises(ValueError):
        compare([original], [], ("request",))


def test_stops_and_successes_are_counted_separately() -> None:
    """Report stopped workflows separately from completed ones."""
    stopped: Row = {"case": 1, "grade": "stopped"}
    missed: Row = {"case": 2, "grade": "deferred"}
    result = compare([stopped, missed], [stopped, {**missed, "grade": "exact"}], ("case",))
    assert result["after"] == {"stopped": 1, "exact": 1}
    assert result["changes"] == [{"case": 2, "from": "deferred", "to": "exact"}]

    with pytest.raises(ValueError):
        compare([stopped], [{**stopped, "grade": "unsafe"}], ("case",))


def test_distinguish_a_split_from_an_unresolved_gap() -> None:
    """Distinguish incorrect splitting from a correctly identified gap."""
    case: Row = {"request": "choose a song", "test": "targeted", "supported": True}
    row: Row = {**case, "before": "missed", "after": "completed"}
    before: Row = {**case, "decision": "itemizer"}
    after: Row = {**case, "decision": "local"}
    counts = split_decisions([row], [before], [after])
    assert counts["targeted"]["supported"] == {"before": {"itemizer": 1}, "after": {"local": 1}}
    assert row["with_itemizer_before"] == "itemizer"

    with pytest.raises(ValueError, match="Different local decision"):
        split_decisions([row], [before], [{**case, "decision": "gap"}])

    with pytest.raises(ValueError, match="Different input"):
        split_decisions([row], [before], [{**after, "request": "delete"}])
