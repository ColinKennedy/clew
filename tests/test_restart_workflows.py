"""Resume an existing workflow on a fresh worker and check the next user action."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from checks import present, record, records
from test_durable_plans import Backend

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from clew.index import SearchIndex
    from clew.persistence import SQLitePlanStore


import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from clew import (
    AuthoringTools,
    Fact,
    ObservedState,
    PlanTools,
    PlanTracker,
    Scenario,
    Step,
    StepReceipt,
    ToolFailure,
)
from clew.planning import Planner
from clew.session import Session, Turn
from fakes import FakeDriver, FakeGapFiller
from test_durable_plans import CHAT, durable_book, fresh
from test_durable_plans import store as store
from test_external_waits import SAVED
from test_plan_review import INTENTS, START, chain_plan, make_planner
from test_plan_review import index as index
from test_plan_review import library as library
from test_repeat_guard import SUBMIT, Jobs, plan
from test_short_plan_auto_run import CONFIRM, OPEN, OPENED


class Review(Protocol):
    """Factory that opens a review session on the shared store."""

    def __call__(self, *, defaults: bool = False) -> Session:
        """Open a session, optionally using example values as defaults."""


class SavedViews:
    """Fake view provider whose state survives a restart."""

    def __init__(self) -> None:
        """Start on the ``start`` view with nothing saved."""
        self.current: object = "start"
        self.saved: dict[str, object] = {}
        self.pinned = False
        self.count = 0

    def current_view(self) -> object:
        """Return the view now showing."""
        return self.current

    def capture_view(self) -> str:
        """Save the current view and return a private handle for it."""
        self.count += 1
        handle = f"private-{self.count}"
        self.saved[handle] = self.current

        return handle

    def restore_view(self, handle: str) -> None:
        """Return to a saved view, failing if pinned or expired."""
        if self.pinned:
            raise ValueError("View is pinned")

        if handle not in self.saved:
            raise ValueError("Expired view")

        self.current = self.saved[handle]

    def release_view(self, handle: str) -> None:
        """Forget a saved view."""
        del self.saved[handle]

    def capture(self) -> dict[str, object]:
        """Export the saved views for persistence."""
        return {"views": dict(self.saved), "count": self.count}

    def reopen(self, data: dict[str, object]) -> None:
        """Restore views from a nonempty snapshot."""
        # The journal also calls HostState.reopen for an empty snapshot.
        if data:  # colint: ignore[API-001]
            self.saved = record(data["views"])
            count = data["count"]
            assert isinstance(count, int)
            self.count = count


def _fake_driver(session: Session) -> FakeDriver:
    driver = session.tracker.driver
    assert isinstance(driver, FakeDriver)

    return driver


def _fake_filler(session: Session) -> FakeGapFiller:
    filler = session.filler
    assert isinstance(filler, FakeGapFiller)

    return filler


@pytest.fixture
def review(
    store: SQLitePlanStore | Backend, library: dict[str, Scenario], index: SearchIndex
) -> Review:
    """Build sessions that share one store, as separate process runs would."""
    def open_review(*, defaults: bool = False) -> Session:
        planner = make_planner(library, index, itemizer=SimpleNamespace(itemize=lambda _: INTENTS))
        driver = FakeDriver(START)

        return Session(
            planner,
            PlanTracker(driver, library=planner.lib),
            FakeGapFiller(driver),
            use_example_defaults=defaults,
            store=store,
            conversation=CHAT,
        )

    return open_review


def test_missing_values_can_be_bound_after_restart(review: Review) -> None:
    """Allow the user to supply missing values after reopening a plan."""
    initial = review().propose("go")
    assert "shot" in initial.unbound
    worker = review()
    assert present(worker.proposal).unbound == initial.unbound
    worker.bind([("shot", "sh0099"), ("project", "ORBIT")])
    restored = review()
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "sh0099" == present(restored.proposal).bindings["shot"]
    assert "shot" not in present(restored.proposal).unbound
    assert not _fake_driver(restored).executed
    restored.approve()
    assert _fake_driver(restored).executed


def test_example_and_explicit_values_stay_distinct_after_revision(review: Review) -> None:
    """Keep user choices distinct from example defaults across revisions."""
    first = review(defaults=True).propose("go", {"shot": "sh0099"})
    assert "project" in first.defaults
    changed = review().revise([len(first.plan.steps) - 1], note="no")
    restored = review().proposal
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert present(restored).revision == changed.revision == 1
    assert "sh0099" == present(restored).bindings["shot"]
    assert "shot" not in present(restored).defaults
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "project" in present(restored).defaults
    assert present(restored).plan.rejections == changed.plan.rejections
    assert present(restored).plan.rejections


def test_pending_correction_blocks_approval_until_repaired(review: Review) -> None:
    """Block approval of a reopened plan with an unresolved correction."""
    first = review().propose("go")
    rejected = [i for i, step in enumerate(first.plan.steps, 1) if 2 in step.intent_indices]
    note = "Open the task list instead of playing the version."
    PlanTools(review()).revise_plan(rejected, note)
    worker = review()

    with pytest.raises(ValueError, match="pending correction"):
        worker.approve()

    assert not _fake_driver(worker).executed
    PlanTools(worker).revise_plan(rejected, note, [*INTENTS[:2], "open the task list"])
    assert present(review().proposal).revision == first.revision + 1


def test_discard_revision_recovers_parent_progress(store: SQLitePlanStore | Backend) -> None:
    """Restore the parent's progress when discarding a saved revision."""

    def reopen() -> PlanTools:
        return fresh(store, steps=(OPEN, CONFIRM))

    tools = reopen()
    tools.session.tracker.stepwise = True
    tools.configure_auto_run(0)
    tools.propose_plan("open project then confirm project")
    tools.approve_plan(run_through=False)
    tools.advance_plan()
    parent = record(tools.show_plan()["plan"])
    assert 2 == parent["current_step"]
    tools.revise_plan([])
    assert reopen().session.proposal
    reopen().discard_plan()
    resumed = record(reopen().show_plan()["plan"])
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "paused" == resumed["status"]
    assert resumed["revision"] == parent["revision"]
    assert resumed["steps"][0]["id"] == parent["steps"][0]["id"]
    assert resumed["steps"][0]["progress"] == parent["steps"][0]["progress"]


@pytest.mark.parametrize("limit, count, expected", [(0, 1, 0), (1, 1, 1), (1, 2, 0), (2, 2, 2)])
def test_auto_run_limit_survives_until_next_request(
    store: SQLitePlanStore | Backend, limit: int, count: int, expected: int
) -> None:
    """Keep the automatic execution limit until a new request begins."""
    inspect = Step(
        "inspect",
        look="Inspect project",
        phrases=("inspect project",),
        requires=frozenset({OPENED}),
    )
    steps = (OPEN, inspect)
    request = "open project" if count == 1 else "open project then inspect project"
    fresh(store, steps=steps).configure_auto_run(limit)
    worker = fresh(store, steps=steps)
    result = record(worker.propose_plan(request)["plan"])
    assert len(result["steps"]) == count
    assert len(_fake_driver(worker.session).executed) == expected
    assert result["phase"] == ("running" if expected else "proposal")
    restored = fresh(store, steps=steps)
    assert restored.show_plan()["plan"] == result
    assert not _fake_driver(restored.session).executed


def test_repair_keeps_original_occurrences(store: SQLitePlanStore | Backend) -> None:
    """Preserve step identities when repairing a reopened plan."""
    route = chain_plan()
    library = {"chain": Scenario("chain", tuple(present(s.step) for s in route.steps))}

    def reopen() -> Session:
        driver = FakeDriver()

        return Session(
            Mock(spec=Planner),
            PlanTracker(driver, library=library, stepwise=True),
            FakeGapFiller(driver),
            store=store,
            conversation=CHAT,
        )

    before = reopen()
    before.start_plan(route)
    next_id = present(before.state).steps[1].planned.occurrence_id
    before.advance()
    before.turn(Turn.PAUSE)
    worker = reopen()
    worker.turn(Turn.RESUME)
    assert ["chain/sa", "chain/sa"] == present(worker.state).path[:2]
    assert not _fake_driver(worker).executed
    restored = reopen()
    assert present(restored.state).steps[2].planned.occurrence_id == next_id
    restored.advance()
    restored.advance()
    assert ["sa", "sb"] == [s.id for s in _fake_driver(restored).executed]


def test_jump_after_pause_fills_only_missing_prerequisite(
    store: SQLitePlanStore | Backend,
) -> None:
    """Repair only the missing prerequisite after a pause and jump."""
    before = fresh(store).session
    before.start_plan(chain_plan())
    before.turn(Turn.PAUSE)
    worker = fresh(store).session
    worker.jump_to(3)
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert [frozenset({Fact.of("c")})] == [call[0] for call in _fake_filler(worker).calls]
    assert ["sd"] == [s.id for s in _fake_driver(worker).executed]
    assert "done" == present(fresh(store).session.state).status


def test_previous_view_respects_current_pin(store: SQLitePlanStore | Backend) -> None:
    """Honor current locks when restoring a saved view."""
    original = SavedViews()
    original.current = {"selected": "sh0030", "collapsed": ["notes"]}
    tools = fresh(store, views=original, host_state=original)
    tools.session.start_plan(plan(OPEN))
    restored = SavedViews()
    restored.pinned = True
    worker = fresh(store, views=restored, host_state=restored)

    with pytest.raises(ToolFailure, match="pinned"):
        worker.restore_plan_view(0)

    assert "start" == restored.current
    restored.pinned = False
    worker.restore_plan_view(0)
    assert restored.current_view() == original.current
    assert not _fake_driver(worker.session).executed


def test_preview_survives_reopen_without_running_step(store: SQLitePlanStore | Backend) -> None:
    """Reopen a preview without executing the previewed action."""

    def reopen(views: SavedViews) -> PlanTools:
        def preview(step: Step) -> None:
            views.current = f"preview {step.id}"

        return fresh(
            store,
            Jobs(),
            steps=(replace(OPEN, action_target=SUBMIT.action_target),),
            views=views,
            host_state=views,
            preview=preview,
        )

    original = SavedViews()
    tools = reopen(original)
    tools.configure_auto_run(0)
    tools.session.propose("open project")
    tools.view_plan_step(1)
    assert "preview open" == original.current
    views = SavedViews()
    worker = reopen(views)
    worker.restore_step_view(1)
    assert views.current == original.current
    assert not _fake_driver(worker.session).executed


def _repeat_decision(store: SQLitePlanStore | Backend) -> tuple[str, str]:
    driver = Jobs()
    session = fresh(store, driver).session
    session.start_plan(plan(SUBMIT), {"shot": "sh10"})
    session.jump_to(0)
    assert 1 == len(driver.executed)

    return present(present(session.state).question_id), present(driver.executed[0].attempt_id)


def test_reopened_consent_cannot_submit_changed_input(store: SQLitePlanStore | Backend) -> None:
    """Reject saved permission to repeat when inputs have changed."""
    question, _ = _repeat_decision(store)
    session = fresh(store, Jobs()).session
    session.bind([("shot", "sh20")])
    worker = fresh(store, Jobs()).session

    with pytest.raises(ValueError, match="changed"):
        worker.answer(True, question_id=question)

    assert not _fake_driver(worker).executed


def test_receipt_arriving_while_closed_prevents_repeat(store: SQLitePlanStore | Backend) -> None:
    """Use receipts received while closed to avoid duplicate submissions."""
    question, attempt = _repeat_decision(store)
    service = Jobs()
    service.receipt = StepReceipt(attempt, {"shot": "sh10"}, frozenset())
    worker = fresh(store, service).session
    assert present(worker.state).question_id == question
    worker.answer(True, question_id=question)
    assert not service.executed
    persisted = fresh(store, Jobs()).session.state
    assert "done" == present(persisted).status
    assert present(persisted).attempts[0]["id"] == attempt


@pytest.mark.parametrize(
    "event", [Fact.of("failed", job="texture"), Fact.of("finished", job="other")]
)
def test_wrong_job_or_failure_never_releases_wait(
    store: SQLitePlanStore | Backend, event: Fact
) -> None:
    """Keep waiting when the reported job failed or has a different ID."""
    initial = fresh(store).session
    initial.start_plan(plan(Step("inspect", requires=frozenset({SAVED}))))
    worker = fresh(store).session
    worker.reconcile(ObservedState(facts=frozenset({event})))
    assert "waiting" == present(fresh(store).session.state).status
    worker.reconcile(ObservedState(facts=frozenset({SAVED})))
    assert "resume_offer" == present(present(fresh(store).session.state).question).kind
    assert not _fake_driver(worker).executed


def test_rejected_revision_keeps_its_diagnostic(review: Review) -> None:
    """Restore the explanation for rejecting a revision."""
    initial = review().propose("go")
    rejected = [i for i, step in enumerate(initial.plan.steps, 1) if 2 in step.intent_indices]
    replacement = "synchronize the quantum toaster"
    tools = PlanTools(review())
    tools.revise_plan(rejected, replacement, [*INTENTS[:2], replacement])
    expected = records(tools.show_plan()["issues"])
    assert expected[0]["details"]["intent"] == replacement
    assert any(issue["code"] == "partial_coverage" for issue in expected)
    worker = PlanTools(review())
    assert worker.show_plan()["issues"] == expected
    assert worker.plan_status()["issues"] == expected
    assert not _fake_driver(worker.session).executed


def test_mcp_reconnect_reads_current_progress_without_replaying_events(
    store: SQLitePlanStore | Backend,
) -> None:
    """Read current progress on MCP reconnect without replaying old events."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client

    from clew.mcp_server import build_server
    from mcp_resources import CURRENT, STATUS, read

    service = FakeDriver()

    def worker() -> PlanTools:
        return fresh(store, service, steps=(OPEN, CONFIRM))

    tools = worker()
    tools.session.tracker.stepwise = True
    tools.configure_auto_run(0)
    proposal = record(tools.propose_plan("open project then confirm project")["plan"])

    async def snapshot() -> dict[str, object]:
        server = build_server(AuthoringTools(), plan=worker())

        async with Client(server) as client:
            full = await read(client.read_resource, CURRENT)
            compact = await read(client.read_resource, STATUS)
            full_plan, compact_plan = record(full["plan"]), record(compact["plan"])
            assert full_plan["id"] == compact_plan["id"] == proposal["id"]
            assert full_plan["current_step"] == compact_plan["current_step"]
            assert not full["events"] and not compact["events"]

            return record(full["plan"])

    assert asyncio.run(snapshot()) == proposal
    another = worker()
    another.approve_plan(run_through=False)
    another.advance_plan()
    saved = present(store.load(CHAT)).token
    assert 2 == asyncio.run(snapshot())["current_step"]
    assert present(store.load(CHAT)).token == saved
    assert 1 == len(service.executed)


def test_mcp_resubscribe_after_missing_a_change(store: SQLitePlanStore | Backend) -> None:
    """Recover missed changes when an MCP client subscribes again."""
    pytest.importorskip("mcp")
    # NOTE: needs the optional `mcp` extra, so only the code that uses it imports it.
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book
    from mcp_resources import next_change, read

    uri = "clew://plans/versions"
    service = FakeDriver()
    writer = durable_book(store, service)
    pid = record(writer.propose("open project")["plan"])["id"]

    def launch() -> MCPServer[None]:
        server: MCPServer[None] = MCPServer("worker")
        register_book(server, durable_book(store, service))

        return server

    async def reconnect() -> None:
        async with Client(launch()) as client:
            previous = await read(client.read_resource, uri)

        question = record(writer.open(pid).continue_at_step(1)["plan"])["question"]

        async with (
            Client(launch()) as client,
            client.listen(resource_subscriptions=[uri]) as updates,
        ):
            latest = await read(client.read_resource, uri)
            assert previous[pid] != latest[pid] == writer.versions()[pid]
            writer.open(pid).answer_plan(False, question["id"])
            await next_change(updates, uri)
            current = await read(client.read_resource, uri)
            assert latest[pid] != current[pid] == writer.versions()[pid]

    asyncio.run(reconnect())
    assert 1 == len(service.executed)
