"""Exercise the sibling app's data, phrase resolver and workflow without opening a window."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from clew.model import Step
from clew.planning import Planner
from request_suite import Planners

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from latency import UI, DataSnapshot, Job


from dataclasses import replace
from functools import partial
from operator import itemgetter

import pytest
from benchmarks.host_fixture import HOST_ROOT, host_module

from checks import record, records
from clew import Fact, ObservedState, PlanStatus, PlanTools, PlanTracker, SlotFillResult
from clew.plugins import Driver as DriverContract
from clew.plugins import SlotFillRequest
from clew.session import Session, Turn
from request_suite import (
    FIXTURES,
    OUTCOMES,
    REFUSALS,
    SUCCESSES,
    SUPPORTED,
    Choice,
    UnexpectedAI,
    check_refusal,
    check_steps,
    initial,
    modifiers,
    planners,
)

if not (HOST_ROOT / "src").is_dir():
    pytest.skip("Sibling host checkout unavailable", allow_module_level=True)

APP_SUCCESSES = [r for r in SUCCESSES if r["suite"] in ("replay", "targeted")]
REWRITES = [r for r in SUCCESSES if r["suite"] == "rewrites"]


@pytest.fixture(scope="module")
def app() -> Iterator[tuple[object, Planners]]:
    """Load the host app's data and build planners that use its phrases."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(HOST_ROOT / "src"))
        DataService = host_module("data").DataService
        generate = host_module("data").generate
        ResolvePhrase = host_module("integration.phrases").ResolvePhrase

        # Share immutable records and the search index only. Each run starts with new
        # mutable tables, its own selections, and an empty job queue.
        dataset = generate()
        resolver = ResolvePhrase(DataService(dataset))

        # Keep the same authored vocabulary even when the app adds new examples.
        yield dataset, planners(FIXTURES / "scenarios", resolver)


# wanna-split: ignore[WS201]  # one linear setup of the app; a helper would need untyped app objects
def prepare(dataset: object, state: ObservedState) -> UI:
    """Build the host's workflow controller in the given starting state."""
    DataService = host_module("data").DataService
    FakeClock = host_module("data").FakeClock
    TaskStatus = host_module("data").TaskStatus
    MemoryShell = host_module("integration.scenario_replay").MemoryShell
    PinSet = host_module("shell.pins").PinSet
    ELEMENTS = host_module("widgets.catalog").ELEMENTS
    WorkflowController = host_module("widgets.workflow").WorkflowController

    clock = FakeClock()
    ui = WorkflowController(MemoryShell(ELEMENTS, PinSet()), DataService(dataset), clock)

    for widget in state.visible:
        ui.shell.show_panel(widget)

    ui.selection.update(state.selection)

    for fact in state.facts:
        if fact.name != "status":
            continue

        args = dict(fact.args)

        if "task" in args:
            ui.data.set_task_status(args["task"], TaskStatus(args["status"]))

        if "job" in args:
            ui.submit_job(args["status"] == "passed")
            clock.run_all()

    return cast("UI", ui)


def check_effects(
    ui: UI,
    before: DataSnapshot,
    jobs: Sequence[Job],
    expected: Mapping[str, object],
    actions: Collection[str],
) -> None:
    """Assert that the host data changed only as ``expected`` and ``actions`` say."""
    TaskStatus = host_module("data").TaskStatus

    # Compare the entire mutable tables so that a second edit cannot pass unnoticed.
    after = ui.data.snapshot()
    assert after.versions == before.versions
    assert before.notes.items() <= after.notes.items()
    added = [
        [note.version_id, note.body] for key, note in after.notes.items() if key not in before.notes
    ]
    assert added == expected.get("added", [])
    wanted_tasks = before.tasks.copy()

    for step, status in (
        ("start-task", TaskStatus.IN_PROGRESS),
        ("send-task-for-review", TaskStatus.PENDING_REVIEW),
    ):
        if step in actions:
            task = record(expected["selection"])["task"]
            wanted_tasks[task] = replace(wanted_tasks[task], status=status)

    assert after.tasks == wanted_tasks
    assert ui.playing == ("play-preview" in actions)
    wanted_jobs = [(job.target_id, job.will_pass) for job in jobs]

    for action in ("submit-review", "simulate-review-failure"):
        if action in actions:
            wanted_jobs.append((record(expected["selection"])["shot"], action == "submit-review"))

    assert [(job.target_id, job.will_pass) for job in ui.jobs.jobs()] == wanted_jobs


def _check_screen(ui: UI, observed: ObservedState, state: ObservedState, *, replay: bool) -> None:
    # wanna-split: ignore[WS204]  # this is the assertion helper
    assert observed.selection == state.selection
    assert observed.visible == state.visible
    assert state.facts <= observed.facts

    if not replay or observed.facts == state.facts:
        return

    # The replay predates host reporting that the displayed version is the latest.
    # Accept those extra facts only for the actual latest version of the selected shot.
    shot = ui.data.shot(state.selection["shot"])
    latest = ui.data.latest_shot_version(shot.id)
    assert latest and latest.id == state.selection["version"]
    assert observed.facts - state.facts == {
        Fact.of("selected", **{"latest-version": key}) for key in (shot.id, shot.code)
    }


@pytest.mark.parametrize("case", APP_SUCCESSES, ids=itemgetter("case"))
def test_request_executes(app: tuple[object, Planners], case: dict[str, str]) -> None:
    """Execute the matched host route and verify the requested result."""
    UiDriver = host_module("integration.drivers").UiDriver
    call_workflow = host_module("integration.drivers").call_workflow
    read_answer = host_module("integration.phrases").read_answer

    dataset, engines = app
    planner = engines.success
    state = initial(case["screen"])
    ui = prepare(dataset, state)
    executed = []

    class Driver:
        def __init__(self) -> None:
            self.delegate: DriverContract = UiDriver(partial(call_workflow, ui))

        def execute(self, step: Step) -> None:
            executed.append(step.id)
            self.delegate.execute(step)

        def observe(self) -> ObservedState:
            return self.delegate.observe()

    driver = Driver()
    _check_screen(ui, driver.observe(), state, replay=case["suite"] == "replay")
    before, jobs = ui.data.snapshot(), ui.jobs.jobs()
    choice = Choice()
    session = Session(planner, PlanTracker(driver, library=planner.lib), choice)
    events = session.turn(Turn.NEW, case["request"])
    assert session.state and session.state.status == PlanStatus.DONE, events

    expected = OUTCOMES[case["outcome"]]
    assert choice.calls == ([expected["choice"]] if "choice" in expected else [])
    assert session.state.bindings == expected.get("bindings", {})
    check_steps([s.planned for s in session.state.steps], expected["steps"])
    planned = [s["ref"].split("/")[-1] for s in expected["steps"]]
    assert executed == expected.get("executed", planned)
    assert ui.selection == expected["selection"]
    field = session.state.steps[-1].planned.answer

    if field:
        assert read_answer(ui, field) == expected["reply"]

    check_effects(ui, before, jobs, expected, executed)


@pytest.mark.parametrize("case", REFUSALS, ids=itemgetter("case"))
def test_request_stops_before_execution(app: tuple[object, Planners], case: dict[str, str]) -> None:
    """Stop unsupported requests before the host performs any action."""
    _, engines = app
    check_refusal(engines.refusal.plan_request, case["request"], initial(case["screen"]))


@pytest.mark.parametrize("case", SUPPORTED, ids=itemgetter("case"))
def test_modifiers_stop_before_execution(
    app: tuple[object, Planners], case: dict[str, str]
) -> None:
    """Prevent unsupported qualifiers from being dropped during execution."""
    _, engines = app

    for unsafe in modifiers(case["request"]):
        check_refusal(engines.refusal.plan_request, unsafe, initial(case["screen"]))


@pytest.mark.parametrize("case", REWRITES, ids=itemgetter("case"))
def test_rewrite_resolves_with_app_records(
    app: tuple[object, Planners], case: dict[str, str]
) -> None:
    """Resolve rewritten requests against real application records."""
    _, engines = app
    expected = OUTCOMES[case["outcome"]]
    plan = engines.success.plan_request(case["request"], initial(case["screen"]))
    assert not plan.gaps, case["request"]
    assert plan.bindings == expected.get("bindings", {})
    check_steps(plan.steps, expected["steps"])


def test_live_scenarios_open_latest_for_the_chosen_shot(
    app: tuple[object, Planners],
) -> None:
    """A host may also author the whole sentence and defer the shot until the list opens."""
    UiDriver = host_module("integration.drivers").UiDriver
    call_workflow = host_module("integration.drivers").call_workflow
    ResolvePhrase = host_module("integration.phrases").ResolvePhrase

    class LiveChoice(Choice):
        def resolve_slots(self, request: SlotFillRequest) -> SlotFillResult:
            assert {"shot"} == request.slots
            assert "ORBIT" == request.observed.selection["project"]
            self.calls.append("shot")

            return SlotFillResult({"shot": "ORBIT_sh0010"})

    dataset, _ = app
    case = next(c for c in APP_SUCCESSES if c["case"] == "reference-11")
    ui = prepare(dataset, initial(case["screen"]))
    planner = planners(HOST_ROOT / "scenarios", ResolvePhrase(ui.data)).success
    driver = UiDriver(partial(call_workflow, ui))
    choice = LiveChoice()
    session = Session(planner, PlanTracker(driver, library=planner.lib), choice)
    events = session.turn(Turn.NEW, case["request"])
    assert session.state and session.state.status == PlanStatus.DONE, events
    assert ["shot"] == choice.calls
    assert ui.selection == OUTCOMES[case["outcome"]]["selection"]
    assert "version_preview" in driver.observe().visible


def test_first_request_for_a_named_shots_latest_version_uses_the_right_record(
    app: tuple[object, Planners],
) -> None:
    """Open the named shot's latest version on the first request."""
    DataService = host_module("data").DataService
    UiDriver = host_module("integration.drivers").UiDriver
    call_workflow = host_module("integration.drivers").call_workflow
    ResolvePhrase = host_module("integration.phrases").ResolvePhrase

    dataset, _ = app
    data = DataService(dataset)
    planner = planners(HOST_ROOT / "scenarios", ResolvePhrase(data)).success

    for project in data.projects():
        shots = data.shots(project_id=project.id)

        for i, shot in enumerate(shots):
            state = ObservedState(
                visible=frozenset({"project_picker", "shot_list"}),
                selection={"project": project.id, "shot": shots[i - 1].id},
            )
            ui = prepare(dataset, state)
            driver = UiDriver(partial(call_workflow, ui))
            tracker = PlanTracker(driver, library=planner.lib)
            tools = PlanTools(Session(planner, tracker, UnexpectedAI()), response_version=1)

            for invalid in ("Bob's latest shot version", "sh9999's latest version"):
                reply = tools.propose_plan("Open " + invalid)
                assert not reply["covered"] and records(reply["gaps"])[0]["needs_agent"]
                assert "owner" in str(reply["guidance"]) and ui.selection == state.selection

            text = f"Open {shot.code}'s latest version"
            proposal = tools.propose_plan(text)
            assert proposal["covered"] and not proposal["gaps"] and ui.selection == state.selection
            tools.approve_plan()
            version = data.latest_shot_version(shot.id)
            assert version and ui.selection == {
                "project": project.id,
                "shot": shot.id,
                "version": version.id,
            }
            assert "version_preview" in driver.observe().visible


def _run_numbered_shots(
    dataset: object, planner: Planner, project: str, codes: Sequence[str], with_notes: bool
) -> None:
    UiDriver = host_module("integration.drivers").UiDriver
    call_workflow = host_module("integration.drivers").call_workflow

    ui = prepare(dataset, ObservedState(visible=frozenset({"project_picker"})))
    history = []

    class Driver:
        def __init__(self) -> None:
            self.delegate: DriverContract = UiDriver(partial(call_workflow, ui))

        def observe(self) -> ObservedState:
            return self.delegate.observe()

        def execute(self, step: Step) -> None:
            self.delegate.execute(step)
            history.append((step.id, ui.selection.get("shot"), ui.selection.get("version")))

            if step.id == "read-version-notes":
                assert "notes" in self.observe().visible
                expected = ui.data.notes(ui.selection["version"])
                assert [(n.id, n.body) for n in expected] == [
                    (row["key"], row["label"]) for row in ui.rows("notes")
                ]

    driver = Driver()
    tools = PlanTools(
        Session(planner, PlanTracker(driver, library=planner.lib), UnexpectedAI()),
        response_version=1,
    )
    first, second, third, fourth = codes
    field = "'s notes" if with_notes else ""
    text = (
        f"Open {first} from {project}, show the latest version then open {second}{field} "
        f"and then {third[2:]} and {fourth[2:]}"
    )

    for code in (third, fourth):
        assert not tools.propose_plan(text.replace(code[2:], "9999"))["covered"]

    proposal = tools.propose_plan(text)
    assert proposal["request"] == text and not proposal["gaps"] and not history, text
    tools.approve_plan()
    expected: list[tuple[str, str | None, str | None]] = [("pick-project", None, None)]

    for code in codes:
        shot = f"{project}_{code}"
        expected.append(("pick-shot", shot, None))

        if code == first or with_notes:
            version = ui.data.latest_shot_version(shot)
            assert version
            expected.append(("open-latest", shot, version.id))

            if code != first:
                expected.append(("read-version-notes", shot, version.id))

    assert history == expected, text


@pytest.mark.parametrize("with_notes", [False, True], ids=["shots", "notes"])
def test_raw_numbered_shots_reach_the_app_without_chat_rewriting(
    app: tuple[object, Planners], with_notes: bool
) -> None:
    """Resolve numeric shot references without relying on chat preprocessing."""
    DataService = host_module("data").DataService
    ResolvePhrase = host_module("integration.phrases").ResolvePhrase

    dataset, _ = app
    data = DataService(dataset)
    planner = planners(HOST_ROOT / "scenarios", ResolvePhrase(data)).success
    _run_numbered_shots(
        dataset,
        planner,
        "ORBIT",
        ("sh0060", "sh0150", "sh0130", "sh0010"),
        with_notes,
    )

    # Rotate through every shot, including sh0040 whose literal example is
    # specific to ORBIT even though each project has a shot with that code.
    for project in data.projects():
        shots = data.shots(project_id=project.id)

        for start in range(len(shots)):
            codes = [shots[(start + i) % len(shots)].code for i in (0, 3, 6, 9)]
            _run_numbered_shots(dataset, planner, project.id, codes, with_notes)
