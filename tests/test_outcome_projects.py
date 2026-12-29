"""Exercise four small host projects without Qt, a model or any other repository."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol

from checks import present

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from clew.planning import Plan
    from clew.plugins import JudgeBatch


import csv
from copy import copy
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from unittest.mock import Mock

import pytest

from clew import (
    Fact,
    ObservedState,
    PhraseMatch,
    PhraseResolution,
    Planner,
    PlanStatus,
    PlanTracker,
    RankingConfig,
    Step,
)
from clew.plugins import GapFiller, Itemizer, Judge
from clew.session import Session
from clew.vocabulary import default_vocabulary

ROOT = Path(__file__).parent / "fixtures" / "outcomes"

AUTOMATIC = frozenset((ROOT / "automatic.txt").read_text(encoding="utf-8").split())


@dataclass(frozen=True)
class Project:
    """One fake app domain used to repeat the same outcome cases."""

    name: str
    kind: str
    field: str
    display: str
    records: tuple[str, str]

    @cached_property
    def planner(self) -> Planner:
        """Build a planner whose scenarios select and read this project's records."""
        vocabulary = default_vocabulary()
        vocabulary.define(
            'the {field} of {kind} "{ref}" is "{value}"',
            "{field}({kind}={ref}, {field}={value})",
        )

        return Planner.from_paths(
            ROOT / self.name,
            vocabulary=vocabulary,
            config=RankingConfig(use_meaning=False),
            resolve_phrase=self._resolve,
        )

    def _resolve(
        self, match: PhraseMatch, state: ObservedState
    ) -> PhraseResolution | None:
        selected = state.selection.get(self.kind)
        record = match.values.get(self.kind, selected)

        if record not in self.records:
            return None

        select = f"{self.name}/select"

        return PhraseResolution(
            bindings={self.kind: record},
            before=(select,) if record != selected and match.ref != select else (),
            answer=self.display if match.ref == f"{self.name}/{self.display}" else None,
        )


# Stays here because it needs Project at import.
PROJECTS = (  # colint: ignore[STY-004]
    Project("newsroom", "story", "stage", "deadline", ("S31", "S32")),
    Project("dispatch", "parcel", "status", "locker", ("P40", "P41")),
    Project("helpdesk", "ticket", "status", "assignee", ("T19", "T20")),
    Project("mixer", "channel", "mode", "meter", ("C7", "C8")),
)


class Driver:
    """Operate the targets in the layouts, independently of the planner's predicted facts."""

    def __init__(self, project: Project, start: str) -> None:
        """Start with record ``start`` selected and all records untouched."""
        self.project = project
        self.selected = start
        self.data = dict.fromkeys(project.records, "initial")
        self.actions: list[tuple[str, str]] = []

    def observe(self) -> ObservedState:
        """Report the selected record and every record's value."""
        kind, field = self.project.kind, self.project.field

        return ObservedState(
            visible=frozenset({"list", "details"}),
            selection={kind: self.selected} if self.selected != "-" else {},
            facts=frozenset(
                Fact.of(field, **{kind: record, field: value})
                for record, value in self.data.items()
            ),
        )

    def execute(self, step: Step) -> None:
        """Select, edit or read the record that the step targets."""
        if step.action_target:
            target, value = step.action_target.element_address
            assert value is not None

            if target == "row":
                assert step.action_target.widget == "list" and value in self.data
                self.selected = value
                self.actions.append((value, "select"))
            else:
                assert step.action_target.widget == "details" and target == self.project.field
                assert self.selected in self.data
                self.data[self.selected] = value
                self.actions.append((self.selected, value))
        else:
            # wanna-split: ignore[WS204]  # the fake host checks its input inline
            assert step.explanation_target and step.explanation_target.widget == "details"
            assert (self.project.display, None) == step.explanation_target.element_address
            assert self.selected in self.data
            self.actions.append((self.selected, "read"))


class Reasoner(Itemizer, Judge, Protocol):
    """A host plugin providing both itemization and judging."""


@dataclass(frozen=True)
class Case:
    """One outcome request against one project, with its expected result."""

    project: Project
    case: str
    start: str
    target: str
    result: str
    request: str

    def run(self, *, splitter: Reasoner | None = None) -> bool:
        """Return whether an automatic plan worked. An incorrect proposal always fails."""
        driver = Driver(self.project, self.start)
        planner = self.project.planner

        if splitter:
            planner = copy(planner)
            planner.itemizer = planner.judge = splitter

        session = Session(
            planner, PlanTracker(driver, library=planner.lib), filler=Mock(spec=GapFiller)
        )
        expected = driver.data.copy()
        proposal = session.propose(self.request)
        plan = proposal.plan
        assert not driver.actions and driver.data == expected

        if self.result == "-":
            self.check_refusal(plan)

            return False

        if plan.gaps:
            assert plan.path == ["GAP"] and not plan.cancelled

            return False

        assert not proposal.defaults and not proposal.unbound and not plan.pending_values
        assert not plan.requires_review
        answers = [s.answer for s in plan.steps if s.answer]
        assert answers == ([self.project.display] if self.result == "read" else [])
        session.approve()
        assert present(session.state).status is PlanStatus.DONE, session.state
        self.check_result(driver)

        return True

    def check_result(self, driver: Driver) -> None:
        """Assert that the driver selected and changed only the target record."""
        expected = dict.fromkeys(self.project.records, "initial")
        actions = []

        if self.start != self.target:
            actions.append((self.target, "select"))

        if self.result != "select":
            actions.append((self.target, self.result))

        if self.result not in {"select", "read"}:
            expected[self.target] = self.result

        assert driver.actions == actions
        assert driver.selected == self.target and driver.data == expected

    def check_refusal(self, plan: Plan) -> None:
        """Assert that the request was withdrawn or left as a gap."""
        withdrawn = self.case == "mixer-46"
        # wanna-split: ignore[WS204]  # this is the assertion helper
        assert plan.cancelled == withdrawn, self.request
        assert plan.path == ([] if withdrawn else ["GAP"]), self.request
        assert not plan.bindings


class Echo:
    """Reproduce the accidental authorization that a literal split used to allow."""

    def itemize(self, text: str) -> list[str]:
        """Keep the request as a single intent."""
        return [text]

    def judge(self, text: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Prefer the first candidate."""
        return [0]


def _load_cases() -> Iterator[Case]:
    for project in PROJECTS:
        with (ROOT / project.name / "requests.tsv").open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                yield Case(project, **row)


# Stays here because it needs Case and Driver at import.
CASES = tuple(_load_cases())  # colint: ignore[STY-004]


def test_case_inventory() -> None:
    """Preserve balanced project coverage and distinct outcome requests."""
    assert len({c.case for c in CASES}) == len({c.request for c in CASES}) == 192
    assert len(AUTOMATIC) >= 80
    assert AUTOMATIC.issubset(c.case for c in CASES if c.result != "-")

    for project in PROJECTS:
        rows = [c for c in CASES if c.project == project]
        assert 48 == len(rows)
        assert 24 == sum(c.result == "-" for c in rows)

        for c in rows:
            assert c.start in (*project.records, "-")
            assert c.target in (*project.records, "-")
            assert (c.result == "-") == (c.target == "-")


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.case)
def test_outcome_project(case: Case) -> None:
    """Keep the previously automated project requests working."""
    success = case.run()

    if case.case in AUTOMATIC:
        assert success, case.request


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.case)
def test_installing_a_splitter_never_weakens_record_or_action_checks(case: Case) -> None:
    """Preserve record and action checks when an itemizer is installed."""
    assert case.run(splitter=Echo()) == case.run()


@pytest.mark.parametrize("case", [c for c in CASES if c.result == "-"], ids=lambda c: c.case)
def test_unverified_action_cannot_be_authorized_by_a_splitter_alone(case: Case) -> None:
    """Prevent a literal split from authorizing an unverified action."""
    planner = copy(case.project.planner)
    planner.itemizer = planner.judge = Echo()
    planner.resolve_phrase = None
    driver = Driver(case.project, case.start)
    case.check_refusal(planner.plan_request(case.request, driver.observe()))


@pytest.mark.parametrize("case", [c for c in CASES if c.result == "-"], ids=lambda c: c.case)
def test_reject_conflicting_changes_before_judging(case: Case) -> None:
    """Reject contradictory changes before involving a judge."""

    class AcceptEverything:
        def judge_batch(self, batch: JudgeBatch) -> list[int]:
            return [0] * len(batch.questions)

    planner = copy(case.project.planner)
    planner.batch_judge = AcceptEverything()
    state = Driver(case.project, case.start).observe()
    modes: tuple[Literal["batched", "ai"], ...] = ("batched", "ai")

    for mode in modes:
        plan = planner.plan_request(case.request, state, matching=mode)
        case.check_refusal(plan)
        assert not plan.batch_called, case.request
