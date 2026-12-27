"""A net gain alone must never pass a comparison."""

import pytest

from .report import compare, split_decisions


def test_keeps_successes_even_when_total_goes_up():
    """Retain individual successes when aggregate counts change."""
    old = [{"case": n, "grade": g} for n, g in enumerate(["exact", "deferred", "deferred"])]
    new = [{"case": n, "grade": g} for n, g in enumerate(["deferred", "exact", "exact"])]
    with pytest.raises(ValueError, match="Lost success"):
        compare(old, new, ("case",))


def test_checks_observations_and_order():
    """Require the expected observations in the order the user requested."""
    original = {"request": "read", "initial": "A", "grade": "exact", "selection": "A"}
    for change in (
        {"initial": "B"},
        {"request": "write"},
        {"selection": "B"},
        {"grade": "wrong"},
    ):
        with pytest.raises(ValueError):
            compare([original], [{**original, **change}], ("request", "initial"))
    with pytest.raises(ValueError):
        compare([original], [], ("request",))


def test_stops_and_successes_are_counted_separately():
    """Report stopped workflows separately from completed ones."""
    stopped = {"case": 1, "grade": "stopped"}
    missed = {"case": 2, "grade": "deferred"}
    result = compare([stopped, missed], [stopped, dict(missed, grade="exact")], ("case",))
    assert result["after"] == {"stopped": 1, "exact": 1}
    assert result["changes"] == [{"case": 2, "from": "deferred", "to": "exact"}]
    with pytest.raises(ValueError):
        compare([stopped], [dict(stopped, grade="unsafe")], ("case",))


def test_distinguish_a_split_from_an_unresolved_gap():
    """Distinguish incorrect splitting from a correctly identified gap."""
    case = {"request": "choose a song", "test": "targeted", "supported": True}
    row = dict(case, before="missed", after="completed")
    before = dict(case, decision="itemizer")
    after = dict(case, decision="local")
    counts = split_decisions([row], [before], [after])
    assert counts["targeted"]["supported"] == {"before": {"itemizer": 1}, "after": {"local": 1}}
    assert row["with_itemizer_before"] == "itemizer"
    with pytest.raises(ValueError, match="Different local decision"):
        split_decisions([row], [before], [dict(case, decision="gap")])
    with pytest.raises(ValueError, match="Different input"):
        split_decisions([row], [before], [dict(after, request="delete")])
