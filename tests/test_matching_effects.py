"""Replay measured requests through the sibling workflow, without Qt or a model."""

from collections import Counter
from dataclasses import replace
from functools import partial
from operator import itemgetter

import pytest
from benchmarks.host_fixture import host_module

from clew import Fact, PlanStatus, PlanTracker, SearchIndex, load_library
from clew.session import Session
from local_outcomes import CASES, MEASURED
from request_suite import FIXTURES, UnexpectedAI, initial
from test_host_requests import app as app
from test_host_requests import check_effects, prepare
from test_matching_trials import REPLIES
from test_selective_matching import BENCHMARKS, Recorded


@pytest.fixture(scope="module")
def experiment(app):
    DataService = host_module("data").DataService
    ResolvePhrase = host_module("integration.phrases").ResolvePhrase

    dataset, _ = app
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(BENCHMARKS))
        from splitter.generalization.matching_trials import Combined

        library = load_library(FIXTURES / "scenarios")
        index = SearchIndex.build(library)
        resolver = ResolvePhrase(DataService(dataset))

        def build(case):
            model = UnexpectedAI()
            if case["case"] in REPLIES:
                model = Recorded(case["request"], *REPLIES[case["case"]])
            return Combined(
                library, index, itemizer=model, judge=model,
                resolve_phrase=resolver, text_slots=("body",),
            )

        yield dataset, build


def test_outcome_coverage():
    """Preserve the measured mix of rewrite, selection and review cases."""
    assert len({r["case"] for r in CASES}) == 72
    assert Counter(
        (r["case"].startswith("rewrite-"), "selection" in r, r["review"]) for r in CASES
    ) == {
        (True, True, False): 37,
        (True, True, True): 2,
        (True, False, False): 17,
        (False, True, False): 13,
        (False, True, True): 3,
    }


def replay(experiment, case, start):
    UiDriver = host_module("integration.drivers").UiDriver
    call_workflow = host_module("integration.drivers").call_workflow
    read_answer = host_module("integration.phrases").read_answer

    dataset, build = experiment
    planner = build(case)
    ui = prepare(dataset, start)
    actions = []

    class Driver(UiDriver):
        def execute(self, step):
            super().execute(step)
            actions.append(step.id)

    driver = Driver(partial(call_workflow, ui))
    before, jobs = ui.data.snapshot(), ui.jobs.jobs()
    observed = driver.observe()
    session = Session(planner, PlanTracker(driver, library=planner.lib), UnexpectedAI())
    proposal = session.propose(case["request"])
    assert proposal.plan.requires_review is case["review"]
    assert driver.observe() == observed and not actions
    assert ui.data.snapshot() == before and ui.jobs.jobs() == jobs
    if "selection" not in case:
        assert proposal.plan.path == ["GAP"]
        return
    assert not proposal.plan.gaps and not proposal.unbound
    session.approve()
    assert session.state and session.state.status == PlanStatus.DONE
    assert actions == case["executed"]
    assert ui.selection == case["selection"]
    field = session.state.steps[-1].planned.answer
    assert (read_answer(ui, field) if field else None) == case.get("reply")
    check_effects(ui, before, jobs, case, actions)
    if "read-version-notes" in actions:
        assert "notes" in driver.observe().visible
    if {"inspect-failed-review", "check-review"} & set(actions):
        assert "job_monitor" in driver.observe().visible


@pytest.mark.parametrize("case", CASES, ids=itemgetter("case"))
def test_measured_workflow(experiment, case):
    """Replay measured requests against the experimental matching strategy."""
    replay(experiment, case, initial(case))


@pytest.mark.parametrize("case", MEASURED, ids=itemgetter("case"))
def test_installed_planner_workflow(app, case):
    """Verify the installed planner reproduces measured workflow outcomes."""
    dataset, planners = app
    replay((dataset, lambda _: planners.success), case, initial(case))


def test_send_for_review_also_works_when_the_task_is_still_in_progress(experiment):
    """Submit a task for review even when it is still in progress."""
    # In the measured run, selecting the task revealed it was already pending.
    case = next(row for row in CASES if row["case"] == "archive-ph0_080")
    state = initial(case)
    task = case["selection"]["task"]
    changed = frozenset(
        Fact.of("status", task=task, status="in_progress")
        if f.name == "status" and f.kwargs.get("task") == task else f for f in state.facts
    )
    assert changed != state.facts
    replay(
        experiment, dict(case, executed=["pick-task", "send-task-for-review"]),
        replace(state, facts=changed),
    )
