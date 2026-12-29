"""Frozen inputs and externally visible results for the local text planner."""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from clew.model import Pin, Scenario, Step
    from clew.phrases import PhraseResolver
    from clew.planning import Plan, PlannedStep
    from clew.plugins import GapFillResult


import csv
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from clew import Fact, ObservedState, Planner, RankingConfig, SearchIndex, load_library

FIXTURES = Path(__file__).parent / "fixtures" / "text_requests"


class ExpectedStep(TypedDict, total=False):
    """Fields that a request case expects of one planned step."""

    ref: str
    target: str
    look: str
    guard: dict[str, str]
    answer: str
    results: list[str]


class Outcome(TypedDict, total=False):
    """Fields that a request case expects of the whole plan."""

    name: str
    steps: list[ExpectedStep]
    selection: dict[str, str]
    bindings: dict[str, str]
    added: list[list[str]]
    reply: str | list[str] | int | bool
    executed: list[str]
    choice: str


class _Screen(TypedDict):
    name: str
    visible: list[str]
    selection: dict[str, str]
    facts: list[tuple[str, dict[str, str]]]


class UnexpectedAI:
    """A success must still take the local route when a host has installed AI plugins."""

    def itemize(self, request: str) -> list[str]:
        """Fail the test, since no model should split this request."""
        pytest.fail(f"Asked a model to split {request!r}")

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Fail the test, since no model should judge these candidates."""
        pytest.fail(f"Asked a model to judge {intent!r}")

    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        """Fail the test, since no general gap fill is expected."""
        pytest.fail(f"Unexpected general gap fill for {intent!r}")


class Choice(UnexpectedAI):
    """The host can choose an ID. The planner must verify it before acting."""

    def __init__(self) -> None:
        """Start with no recorded slot requests."""
        self.calls: list[str] = []

    # API-002: the planner sets this signature.
    def choose(  # colint: ignore[API-002]
        self, slot: str, intent: str, state: ObservedState
    ) -> dict[str, str]:
        """Record the slot and pick shot ``sh0010`` in the selected project."""
        self.calls.append(slot)

        return {"project": state.selection.get("project", "ORBIT"), "shot": "sh0010"}


@dataclass(frozen=True)
class Planners:
    """Planners with a splitter (``success``) and without one (``refusal``)."""

    success: Planner
    refusal: Planner


def read_cases(name: str) -> list[dict[str, str]]:
    """Read a tab-separated fixture file as one dictionary per row."""
    with (FIXTURES / name).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src, delimiter="\t", quoting=csv.QUOTE_NONE))


# Stays here because it needs read_cases at import.
REQUESTS = read_cases("requests.tsv")  # colint: ignore[STY-004]
# Stays here because it needs read_cases at import.
EXAMPLES = read_cases("examples.tsv")  # colint: ignore[STY-004]


def _outcomes(name: str) -> dict[str, Outcome]:
    lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    items: list[Outcome] = [json.loads(line) for line in lines]
    result = {row["name"]: row for row in items}
    assert len(result) == len(items), f"Duplicate key in {name}"

    return result


# Stays here because it needs ExpectedStep and Outcome at import.
OUTCOMES = _outcomes("outcomes.jsonl")  # colint: ignore[STY-004]

# Stays here because it needs OUTCOMES and REQUESTS at import.
SUCCESSES = [r for r in REQUESTS if r["outcome"] in OUTCOMES]  # colint: ignore[STY-004]
# Stays here because it needs REQUESTS at import.
REFUSALS = [r for r in REQUESTS if r["outcome"] == "refuse"]  # colint: ignore[STY-004]
# Stays here because it needs REFUSALS at import.
WITHDRAWALS = {  # colint: ignore[STY-004]
    r["request"]
    for r in REFUSALS
    if r["case"]
    in {
        "prior-challenge-Retract playback",
        "prior-reserved-Reserved 5",
        "prior-new-Quote and play requires stopping",
        "rewrite-056",
    }
}
# Stays here because it needs REQUESTS at import.
SUPPORTED = [  # colint: ignore[STY-004]
    r for r in REQUESTS if r["suite"] in ("replay", "targeted") and r["outcome"] != "refuse"
]


def _screens(name: str) -> dict[str, _Screen]:
    lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    items: list[_Screen] = [json.loads(line) for line in lines]
    result = {row["name"]: row for row in items}
    assert len(result) == len(items), f"Duplicate key in {name}"

    return result


# Stays here because it needs _Screen and _screens at import.
SCREENS = _screens("screens.jsonl")  # colint: ignore[STY-004]


def modifiers(request: str) -> tuple[str, str, str, str]:
    """Keep the original objects but change permission, scope, conditions or timing."""
    command = request.rstrip(".!?")

    return (
        "Do not " + request,
        command + " then delete it",
        command + " unless I approve",
        command + " tomorrow",
    )


def initial(screen: str) -> ObservedState:
    """Return a fresh observation. Never let one test change the next one's selection."""
    row = SCREENS[screen]

    return ObservedState(
        visible=frozenset(row["visible"]),
        selection=dict(row["selection"]),
        facts=frozenset(Fact.of(name, **args) for name, args in row["facts"]),
    )


def make_planner(
    library: dict[str, Scenario],
    index: SearchIndex,
    resolve: PhraseResolver,
    *,
    with_itemizer: bool = True,
) -> Planner:
    # The refusal study measures local plans only. With a splitter, an unrelated
    # request can legitimately be handed to the host for separate handling.
    """Build a keyword-only planner that fails the test if it judges with AI."""
    return Planner(
        library,
        index,
        config=RankingConfig(use_meaning=False),
        itemizer=UnexpectedAI() if with_itemizer else None,
        judge=UnexpectedAI(),
        resolve_phrase=resolve,
        text_slots=("body",),
    )


def planners(directory: Path, resolve: PhraseResolver) -> Planners:
    """Load ``directory`` and build planners with and without a splitter."""
    library = load_library(directory)
    index = SearchIndex.build(library)

    return Planners(
        make_planner(library, index, resolve),
        make_planner(library, index, resolve, with_itemizer=False),
    )


def check_steps(steps: Sequence[PlannedStep], expected: Sequence[ExpectedStep]) -> None:
    """Avoid depending on scores, search order or which example justified a step."""
    refs = [item.ref for item in steps]
    wanted = [s["ref"] for s in expected]
    assert refs == wanted, f"Planned {refs}, expected {wanted}"

    for item, want in zip(steps, expected, strict=True):
        assert item.step is not None, item.ref
        look = item.step.look_target
        fields = {
            "target": str(item.step.action_target) if item.step.action_target else None,
            "look": str(look) if look else None,
            "guard": item.guard,
            "answer": item.answer,
            "results": sorted(map(str, item.facts)),
        }
        expected_fields = {"guard": {}, "results": [], **want}

        for name, value in fields.items():
            required = expected_fields.get(name)
            assert value == required, f"{item.ref} {name} was {value!r}, expected {required!r}"


def check_refusal(
    plan_request: Callable[[str, ObservedState], Plan], text: str, state: ObservedState
) -> None:
    """Plan ``text`` and assert that the planner refused it."""
    assert_refusal(plan_request(text, state), text)


def assert_refusal(plan: Plan, text: str) -> None:
    """Assert that the plan only withdraws or hands off, with no bound values."""
    withdrawn = text in WITHDRAWALS
    # wanna-split: ignore[WS204]  # this is the assertion helper
    assert plan.cancelled == withdrawn, text
    assert plan.path == ([] if withdrawn else ["GAP"]), f"Proposed {plan.path} for {text!r}"
    assert not plan.bindings, f"Bound {plan.bindings} for {text!r}"

    if withdrawn:
        assert not plan.handoff and not plan.batch_called
