"""Score saved UI runs without a particular host, agent, or UI toolkit."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import NotRequired, TypedDict

from clew.model import Fact, ObservedState, Step


class RecordedFact(TypedDict):
    """A fact as saved in a run record."""
    name: str
    args: dict[str, str]


class RunState(TypedDict):
    """An observed UI state as saved in a run record."""
    rows: NotRequired[dict[str, list[str]]]
    row_counts: NotRequired[dict[str, int]]  # noqa: DC06 - serialized observation
    generated_ui: NotRequired[list[dict[str, str | None]]]  # noqa: DC06 - serialized observation
    visible: list[str]
    collapsed: list[str]
    selection: dict[str, str]
    facts: list[RecordedFact]
    surfaces: list[str]
    pins: list[dict[str, str]]


class RunEvent(TypedDict):
    """One UI action in a run, with the state after it."""
    id: NotRequired[str]
    turn: NotRequired[str]
    tool: NotRequired[str]
    origin: NotRequired[str]
    before: NotRequired[RunState]
    action: str
    target: str | None
    ok: bool
    after: RunState


class RunTurn(TypedDict):
    """One conversation turn of a run."""
    id: str
    role: str
    stop: str
    tools: list[dict[str, str]]
    reply: str
    start_event: NotRequired[int]  # noqa: DC06 - serialized observation
    end_event: NotRequired[int]  # noqa: DC06 - serialized observation
    reply_truncated: NotRequired[bool]  # noqa: DC06 - serialized observation


class RunRecord(TypedDict):
    """The saved record of an agent run."""
    version: NotRequired[int]
    turns: NotRequired[list[RunTurn]]
    choices: NotRequired[dict[str, list[str]]]
    stop: NotRequired[str]
    isolation: NotRequired[str]  # noqa: DC06 - serialized observation
    failure: NotRequired[str]
    start: RunState
    events: list[RunEvent]
    end: RunState


@dataclass(frozen=True)
class ExpectedEnd:
    """Only requirements specified by the case are checked at the end of the run."""

    open: frozenset[str] = frozenset()
    collapsed: frozenset[str] = frozenset()
    hidden: frozenset[str] = frozenset()
    facts: frozenset[Fact] = frozenset()

    def descriptions(self) -> list[str]:
        """List each requirement in words."""
        return [
            *(f"{widget} is open" for widget in sorted(self.open)),
            *(f"{widget} is collapsed" for widget in sorted(self.collapsed)),
            *(f"{widget} is hidden" for widget in sorted(self.hidden)),
            *(str(fact) for fact in sorted(self.facts)),
        ]

    def missing(self, state: RunState) -> list[str]:
        """List the requirements that ``state`` does not meet."""
        visible, collapsed = set(state["visible"]), set(state["collapsed"])
        facts = {Fact.of(fact["name"], **fact["args"]) for fact in state["facts"]}
        facts.update(Fact.of("selected", **{key: val}) for key, val in state["selection"].items())
        missing = frozenset(
            fact for fact in self.facts if not any(fact.matches(actual) for actual in facts)
        )

        return ExpectedEnd(
            self.open - (visible - collapsed),
            self.collapsed - (visible & collapsed),
            self.hidden & visible,
            missing,
        ).descriptions()


class RunGrade(TypedDict):
    """The grade given to a run."""
    route_score: float  # noqa: DC06 - key of a JSON record, read by name from stored data
    threshold: float
    end_state_ok: bool | None  # noqa: DC06 - key of a JSON record, read by name from stored data
    end_state_problems: list[str]  # noqa: DC06 - key of a JSON record, read by name from stored data
    off_route_events: list[int]  # noqa: DC06 - key of a JSON record, read by name from stored data
    passed: bool


def record_state(state: ObservedState, *, surfaces: Collection[str] = ()) -> RunState:
    """Convert an observed state to its run record form."""
    pins = sorted(state.pins, key=lambda pin: (str(pin.target), pin.scope.value))

    return {
        "visible": sorted(state.visible),
        "collapsed": sorted(state.collapsed),
        "selection": dict(state.selection),
        "facts": [{"name": fact.name, "args": fact.kwargs} for fact in sorted(state.facts)],
        "surfaces": sorted(surfaces),
        "pins": [pin.to_json() for pin in pins],
    }


def route_widgets(steps: Sequence[Step]) -> frozenset[str]:
    """Widgets identified by the route's cues and layout changes."""
    return frozenset(
        widget
        for step in steps
        for widget in (
            *(
                target.widget
                for target in (step.action_target, step.look_target)
                if target is not None
            ),
            *(change.widget for change in step.changes),
        )
    )


def path_distance(actual: Sequence[str], expected: Sequence[str]) -> int:
    """Count edits needed to change the recorded step sequence into the expected one."""
    previous = list(range(len(expected) + 1))

    for i, ref in enumerate(actual, 1):
        row = [i]

        for j, wanted in enumerate(expected, 1):
            row.append(min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (ref != wanted)))

        previous = row

    return previous[-1]


def _off_route_events(
    record: RunRecord | None,
    expected_path: Sequence[str],
    allowed_widgets: Collection[str],
) -> list[int]:
    """Return the indexes of events that touched or opened something off the route."""
    off_route: list[int] = []

    if not record:
        return off_route

    before = record["start"]

    for index, event in enumerate(record["events"]):
        before = event.get("before", before)
        after = event["after"]
        opened = set(after["visible"]).difference(before["visible"], allowed_widgets)
        new_surfaces = set(after["surfaces"]).difference(before["surfaces"])
        widget = event["target"].partition("/")[0] if event["target"] is not None else None
        unrelated_action = (
            bool(allowed_widgets)
            and event["ok"]
            and event["action"] in {"select", "show", "move", "expand", "collapse", "hide"}
            and widget not in allowed_widgets
        )

        if opened or unrelated_action or (new_surfaces and "GAP" not in expected_path):
            off_route.append(index)

        before = after

    return off_route


def grade_run(
    expected_path: Sequence[str],
    actual_path: Sequence[str],
    record: RunRecord | None,
    *,
    threshold: float,
    expected_end: ExpectedEnd | None = None,
    allowed_widgets: Collection[str] = (),
) -> RunGrade:
    """Score the route and enforce the optional end-state requirements independently."""
    if not 0 <= threshold <= 1:
        raise ValueError("route threshold must be between 0 and 1")

    off_route = _off_route_events(record, expected_path, allowed_widgets)

    distance = path_distance(actual_path, expected_path)
    score = 1 - (distance + len(off_route)) / (
        max(len(actual_path), len(expected_path), 1) + len(off_route)
    )
    problems: list[str] = []

    if expected_end:
        problems = (
            expected_end.missing(record["end"])
            if record is not None else ["No end state was recorded"]
        )

    end_ok = None if expected_end is None else not problems

    return {
        "route_score": score,
        "threshold": threshold,
        "end_state_ok": end_ok,
        "end_state_problems": problems,
        "off_route_events": off_route,
        "passed": score >= threshold and end_ok is not False,
    }
