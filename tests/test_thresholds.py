"""The threshold test runs from one file, replays saved AI answers and works without a model."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, TypedDict, Unpack

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from clew.config import Matching
    from clew.model import ObservedState, Step
    from clew.planning import Plan


import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from clew.cli import main
from clew.config import RankingConfig
from clew.evaluation import AgentRun, evaluate, load_cases
from clew.index import SearchIndex
from clew.loader import load_library
from clew.matrix import conditions
from clew.planning import PlannedStep, Planner, StepKind, StepRole
from clew.thresholds import MissingReplies, ThresholdHost, ThresholdTest, run_thresholds

FEATURE = """\
Feature: Notes
  Scenario: Notes
    # step: open-notes
    When the user opens the notes panel
    # step: save-note
    When the user saves the note
"""
CASES = """\
Feature: Requests
  Scenario: Open
    When request open the notes panel
    Then path notes/open-notes
  @holdout
  Scenario: Weather
    When request show the weather
    Then reject request
"""

calls: list[tuple[str, str, str]] = []


class ProjectWriter(Protocol):
    """Callable that writes a threshold project with some settings changed."""

    def __call__(self, **changes: object) -> Path:
        """Write the project and return its config path."""


class PlanOptions(TypedDict, total=False):
    """Planning options that a threshold host passes through."""

    trace: bool
    ui_preferences: Sequence[str] | None
    matching: Matching


class Splitter:
    """Itemizer that records calls and behaves according to its model name."""

    def __init__(self, model: str, prompt: str) -> None:
        """Remember the model and system prompt."""
        self.who = model, prompt

    def itemize(self, request: str) -> list[str]:
        """Record the call, then split as the model name dictates."""
        calls.append((*self.who, request))

        if self.who[0] == "broken":
            raise ValueError("not JSON")

        if self.who[0] == "offline":
            raise ConnectionError("no network")

        return ["open the notes panel"] if self.who[0] == "eager" else [request]


class Reasoner(Splitter):
    """A ``Splitter`` that can also judge candidates."""

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Record the call and prefer the second candidate."""
        calls.append((*self.who, intent))

        return [1, 0]


@contextmanager
def _connect(model: str, prompt: str) -> Iterator[Splitter]:
    yield Splitter(model, prompt)


def _host() -> ThresholdHost:
    return ThresholdHost(connect=_connect, judges=False)


@contextmanager
def _connect_reasoner(model: str, prompt: str) -> Iterator[Reasoner]:
    yield Reasoner(model, prompt)


def _judging_host() -> ThresholdHost:
    return ThresholdHost(connect=_connect_reasoner)


@pytest.fixture
def project(tmp_path: Path) -> ProjectWriter:
    """Write a threshold project and return a function that rewrites its config."""
    calls.clear()
    (tmp_path / "scenarios").mkdir()
    (tmp_path / "scenarios/notes.feature").write_text(FEATURE, encoding="utf-8")
    (tmp_path / "scenarios/notes.layout.yaml").write_text(
        "start: [notes]\nsteps:\n  open-notes: {action: notes}\n  save-note: {action: notes}\n",
        encoding="utf-8",
    )
    (tmp_path / "cases.feature").write_text(CASES, encoding="utf-8")

    def write(**changes: object) -> Path:
        data = {
            "scenarios": "scenarios",
            "cases": ["cases.feature"],
            "embeddings": False,
            "settings": {"min_keyword": 0},
            **changes,
        }
        path = tmp_path / "thresholds.yaml"
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

        return path

    return write


def test_command_needs_no_ai_and_checks_limits(
    project: ProjectWriter,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Check threshold limits offline without an AI provider."""
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    test = project(
        sweeps={"min_coverage": [0.5, 1]},
        candidates={"never": {"min_keyword": 1000, "weights.meaning": 0}},
        limits={"min_right": 1, "max_wrong": 0},
    )
    out = tmp_path / "out"
    assert 0 == main(["thresholds", str(test), "--output", str(out)])
    rows = json.loads((out / "thresholds.json").read_text(encoding="utf-8"))
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["start", "compare", "candidate", "sweep", "sweep"] == [row["kind"] for row in rows]
    assert {"min_keyword": 1000, "weights.meaning": 0} == rows[2]["changes"]
    assert rows[0]["tuning"]["right"] == rows[0]["holdout"]["right"] == 1
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert [True, False] == [row["shipped"] for row in rows[3:]]
    # A setting that accepts nothing refuses correctly but misses the real request.
    assert rows[2]["tuning"]["missed"] == rows[2]["holdout"]["right"] == 1
    assert "**Passed**" in (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "__THRESHOLD_DATA__" not in (out / "thresholds.html").read_text(encoding="utf-8")
    assert (out / "thresholds.png").is_file()

    strict = project(settings={"min_keyword": 1000}, limits={"min_right": 1})
    assert 1 == main(["thresholds", str(strict), "--output", str(out)])
    assert "below min_right" in capsys.readouterr().out


def test_replies_are_asked_once_then_replayed(
    project: ProjectWriter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Collect each answer once and reuse it on replay."""
    fields = dict(host="test_thresholds:_host", replies="replies.jsonl", models=["plain", "eager"])
    path = project(**fields)
    out = tmp_path / "out"
    assert 2 == main(["thresholds", str(path), "--output", str(out)])
    assert "--live" in capsys.readouterr().err and not calls
    incomplete = json.loads((out / "thresholds.json").read_text(encoding="utf-8"))
    assert incomplete[0]["tuning"]["unanswered"] == incomplete[0]["holdout"]["unanswered"] == 1
    assert all(case["actual"] == [] for case in incomplete[0]["cases"])
    assert "**Incomplete**" in (out / "thresholds.md").read_text(encoding="utf-8")

    with pytest.raises(MissingReplies, match="too low"):
        run_thresholds(ThresholdTest.load(path), out, live=True, max_calls=3)

    report = run_thresholds(ThresholdTest.load(path), out, live=True)
    assert 4 == len(calls)
    outcomes = {row["model"]: row["holdout"] for row in report.rows}
    assert outcomes["plain"]["right"] == 1 and outcomes["eager"]["wrong"] == 1

    replayed = run_thresholds(ThresholdTest.load(path), out)
    assert replayed.rows == report.rows and len(calls) == 4
    changed = project(**fields, prompts={"base": "Be brief"})

    with pytest.raises(MissingReplies):
        run_thresholds(ThresholdTest.load(changed), out)


def _observing_host() -> ThresholdHost:
    return ThresholdHost(observe=lambda case: replace(case.state, visible=frozenset({case.name})))


def test_host_supplies_the_state_its_app_reports(
    project: ProjectWriter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Evaluate against observations supplied by the host."""
    seen = []
    plan_request = Planner.plan_request

    def record(
        self: Planner, request: str, state: ObservedState, **options: Unpack[PlanOptions]
    ) -> Plan:
        seen.append(state.visible)

        return plan_request(self, request, state, **options)

    monkeypatch.setattr(Planner, "plan_request", record)
    path = project(host="test_thresholds:_observing_host")
    run_thresholds(ThresholdTest.load(path), tmp_path / "out", jobs=1)
    assert {frozenset({"cases: Open"}), frozenset({"cases: Weather"})} == set(seen)


def test_judge_replies_are_replayed_too(project: ProjectWriter, tmp_path: Path) -> None:
    """Replay recorded judge responses without another model call."""
    path = project(
        host="test_thresholds:_judging_host",
        replies="replies.jsonl",
        settings={"min_keyword": 0, "judge_margin": 1},
    )
    live = run_thresholds(ThresholdTest.load(path), tmp_path / "out", live=True)
    saved = [json.loads(line) for line in (tmp_path / "replies.jsonl").read_text().splitlines()]
    assert {"itemize", "judge"} == {row["job"] for row in saved}
    asked = len(calls)
    assert run_thresholds(ThresholdTest.load(path), tmp_path / "out").rows == live.rows
    assert len(calls) == asked


def test_bad_answers_are_saved_but_outages_are_not(project: ProjectWriter, tmp_path: Path) -> None:
    """Save incorrect replies for review while excluding service outages."""
    fields = dict(host="test_thresholds:_host", replies="replies.jsonl")
    broken = ThresholdTest.load(project(**fields, models=["broken"]))
    report = run_thresholds(broken, tmp_path / "out", live=True)
    assert report.rows[0]["tuning"]["error"] == 1 and report.problems
    saved = (tmp_path / "replies.jsonl").read_text(encoding="utf-8")
    offline = ThresholdTest.load(project(**fields, models=["offline"]))

    with pytest.raises(ConnectionError):
        run_thresholds(offline, tmp_path / "out", live=True)

    assert (tmp_path / "replies.jsonl").read_text(encoding="utf-8") == saved


def test_worker_processes_give_the_same_rows(project: ProjectWriter, tmp_path: Path) -> None:
    """Produce the same evaluation rows with multiple worker processes."""
    sweeps = {"min_coverage": [0, 0.3, 0.5, 0.8, 1], "beam_width": [1, 2, 4]}
    test = ThresholdTest.load(project(sweeps=sweeps))
    serial = run_thresholds(test, tmp_path / "one", jobs=1)
    parallel = run_thresholds(test, tmp_path / "two", jobs=2)
    assert serial.rows == parallel.rows
    assert 4 == len(run_thresholds(test, tmp_path / "three", only=["beam_width"]).rows)
    output = tmp_path / "selected"
    assert (
        0 == main(
            [
                "thresholds",
                str(project(sweeps=sweeps)),
                "--output",
                str(output),
                "--only",
                "min_coverage",
                "--only",
                "beam_width",
            ]
        )
    )
    rows = json.loads((output / "thresholds.json").read_text(encoding="utf-8"))
    assert {row["setting"] for row in rows if row["kind"] == "sweep"} == set(sweeps)


@pytest.mark.parametrize(
    "changes",
    [
        {"typo": 1},
        {"sweeps": {"nope": [1]}},
        {"sweeps": {"beam_width": [1.5]}},
        {"sweeps": {"weights.keyword": [-1]}},
        {"limits": {"min_right": 2}},
        {"matching": ["psychic"]},
        {"cases": []},
    ],
)
def test_bad_files_fail_before_any_work(
    project: ProjectWriter, tmp_path: Path, changes: dict[str, object]
) -> None:
    """Validate threshold files before starting evaluation."""
    with pytest.raises(ValueError):
        run_thresholds(ThresholdTest.load(project(**changes)), tmp_path / "out")

    assert not (tmp_path / "out").exists()


def test_rejected_request_is_graded_by_evaluate(project: ProjectWriter, tmp_path: Path) -> None:
    """Include refused requests in evaluation grades."""
    path = project()
    library = load_library(path.parent / "scenarios")
    planner = Planner(library, SearchIndex.build(library))
    case = load_cases(path.parent / "cases.feature")[1]
    assert case.reject and case.expected == ()

    for route, passed in ((("GAP", "GAP"), True), (("GAP", "notes/open-notes"), False)):
        [row] = evaluate(
            [case], planner, min_route_score=1, agent=lambda *_, route=route: AgentRun(route)
        )
        assert row["grade"]["passed"] is passed
        assert row["distance"] == int(not passed)


@pytest.mark.parametrize(("extra", "outcome"), [("action", "wrong"), ("gap", "missed")])
def test_route_grading_checks_extra_actions_and_gaps(
    project: ProjectWriter,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: str,
    outcome: str,
) -> None:
    """Penalize extra actions and gaps in route scores."""
    plan_request = Planner.plan_request

    def add_extra(
        self: Planner, request: str, state: ObservedState, **options: Unpack[PlanOptions]
    ) -> Plan:
        plan = plan_request(self, request, state, **options)

        if request != "open the notes panel":
            return plan

        extra_step = (
            plan.steps[0]
            if extra == "action"
            else PlannedStep(StepKind.GAP, StepRole.REQUIREMENT, request, (0,))
        )

        return replace(plan, steps=(*plan.steps, extra_step))

    monkeypatch.setattr(Planner, "plan_request", add_extra)
    report = run_thresholds(ThresholdTest.load(project()), tmp_path / "out", jobs=1)
    assert report.rows[0]["cases"][0]["outcome"] == outcome


def test_settings_by_name_reach_config_and_matrix() -> None:
    """Pass named settings through both configuration and matrix expansion."""
    config = RankingConfig().with_settings({"weights.ui": 0.5, "beam_width": 2, "fusion": "rrf"})
    assert (config.weights.ui, config.beam_width, config.fusion) == (0.5, 2, "rrf")
    assert RankingConfig().with_settings({}) == RankingConfig()
    [cell] = conditions(
        {"thresholds": {"narrow": {"beam_width": 1, "fill_penalty": 0.3}}},
        RankingConfig(),
        [("a", "b")],
    )
    assert cell.config.beam_width == 1 and type(cell.config.beam_width) is int
    assert 0.3 == cell.config.fill_penalty
