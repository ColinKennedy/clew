"""Resume an existing workflow on a fresh worker and check the next user action."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from clew import (
    Fact,
    ObservedState,
    PlanTools,
    PlanTracker,
    Scenario,
    Step,
    StepReceipt,
    ToolFailure,
)
from clew.session import Session, Turn
from fakes import FakeDriver, FakeGapFiller
from test_durable_plans import CHAT, durable_book, fresh
from test_durable_plans import store as store
from test_external_waits import SAVED
from test_plan_review import INTENTS, START, chain_plan, make_planner
from test_plan_review import index as index
from test_plan_review import library as library
from test_plan_views import Views
from test_repeat_guard import SUBMIT, Jobs, plan
from test_short_plan_auto_run import CONFIRM, OPEN, OPENED


@pytest.fixture
def review(store, library, index):
    def open_review(*, defaults=False):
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


def test_missing_values_can_be_bound_after_restart(review):
    """Allow the user to supply missing values after reopening a plan."""
    initial = review().propose("go")
    assert "shot" in initial.unbound
    worker = review()
    assert worker.proposal.unbound == initial.unbound
    worker.bind({"shot": "sh0099", "project": "ORBIT"})
    restored = review()
    assert restored.proposal.bindings["shot"] == "sh0099"
    assert "shot" not in restored.proposal.unbound
    assert not restored.tracker.driver.executed
    restored.approve()
    assert restored.tracker.driver.executed


def test_example_and_explicit_values_stay_distinct_after_revision(review):
    """Keep user choices distinct from example defaults across revisions."""
    first = review(defaults=True).propose("go", {"shot": "sh0099"})
    assert "project" in first.defaults
    changed = review().revise([len(first.plan.steps) - 1], note="no")
    restored = review().proposal
    assert restored.revision == changed.revision == 1
    assert restored.bindings["shot"] == "sh0099"
    assert "shot" not in restored.defaults
    assert "project" in restored.defaults
    assert restored.plan.rejections == changed.plan.rejections
    assert restored.plan.rejections


def test_pending_correction_blocks_approval_until_repaired(review):
    """Block approval of a reopened plan with an unresolved correction."""
    first = review().propose("go")
    rejected = [i for i, step in enumerate(first.plan.steps, 1) if 2 in step.intent_indices]
    note = "Open the task list instead of playing the version."
    PlanTools(review()).revise_plan(rejected, note)
    worker = review()
    with pytest.raises(ValueError, match="pending correction"):
        worker.approve()
    assert not worker.tracker.driver.executed
    PlanTools(worker).revise_plan(rejected, note, [*INTENTS[:2], "open the task list"])
    assert review().proposal.revision == first.revision + 1


def test_discard_revision_recovers_parent_progress(store):
    """Restore the parent's progress when discarding a saved revision."""
    def reopen():
        return fresh(store, steps=(OPEN, CONFIRM))

    tools = reopen()
    tools.session.tracker.stepwise = True
    tools.configure_auto_run(0)
    tools.propose_plan("open project then confirm project")
    tools.approve_plan(run_through=False)
    tools.advance_plan()
    parent = tools.show_plan()["plan"]
    assert parent["current_step"] == 2
    tools.revise_plan([])
    assert reopen().session.proposal
    reopen().discard_plan()
    resumed = reopen().show_plan()["plan"]
    assert resumed["status"] == "paused"
    assert resumed["revision"] == parent["revision"]
    assert resumed["steps"][0]["id"] == parent["steps"][0]["id"]
    assert resumed["steps"][0]["progress"] == parent["steps"][0]["progress"]


@pytest.mark.parametrize("limit, count, expected", [(0, 1, 0), (1, 1, 1), (1, 2, 0), (2, 2, 2)])
def test_auto_run_limit_survives_until_next_request(store, limit, count, expected):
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
    result = worker.propose_plan(request)["plan"]
    assert len(result["steps"]) == count
    assert len(worker.session.tracker.driver.executed) == expected
    assert result["phase"] == ("running" if expected else "proposal")
    restored = fresh(store, steps=steps)
    assert restored.show_plan()["plan"] == result
    assert not restored.session.tracker.driver.executed


def test_repair_keeps_original_occurrences(store):
    """Preserve step identities when repairing a reopened plan."""
    route = chain_plan()
    library = {"chain": Scenario("chain", tuple(s.step for s in route.steps))}

    def reopen():
        driver = FakeDriver()
        return Session(
            SimpleNamespace(),
            PlanTracker(driver, library=library, stepwise=True),
            FakeGapFiller(driver),
            store=store,
            conversation=CHAT,
        )

    before = reopen()
    before.start_plan(route)
    next_id = before.state.steps[1].planned.occurrence_id
    before.advance()
    before.turn(Turn.DETOUR)
    worker = reopen()
    worker.turn(Turn.RESUME)
    assert worker.state.path[:2] == ["chain/sa", "chain/sa"]
    assert not worker.tracker.driver.executed
    restored = reopen()
    assert restored.state.steps[2].planned.occurrence_id == next_id
    restored.advance()
    restored.advance()
    assert [s.id for s in restored.tracker.driver.executed] == ["sa", "sb"]


def test_jump_after_detour_fills_only_missing_prerequisite(store):
    """Repair only the missing prerequisite after a detour and jump."""
    before = fresh(store).session
    before.start_plan(chain_plan())
    before.turn(Turn.DETOUR)
    worker = fresh(store).session
    worker.jump_to(3)
    assert [call[0] for call in worker.filler.calls] == [frozenset({Fact.of("c")})]
    assert [s.id for s in worker.tracker.driver.executed] == ["sd"]
    assert fresh(store).session.state.status == "done"


class SavedViews(Views):
    def capture(self):
        return {"views": dict(self.saved), "count": self.count}

    def reopen(self, data):
        if data:
            self.saved = data["views"]
            self.count = data["count"]


def test_previous_view_respects_current_pin(store):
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
    assert restored.current == "start"
    restored.pinned = False
    worker.restore_plan_view(0)
    assert restored.current == original.current
    assert not worker.session.tracker.driver.executed


def test_preview_survives_reopen_without_running_step(store):
    """Reopen a preview without executing the previewed action."""
    def reopen(views):
        def preview(step):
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
    assert original.current == "preview open"
    views = SavedViews()
    worker = reopen(views)
    worker.restore_step_view(1)
    assert views.current == original.current
    assert not worker.session.tracker.driver.executed


def repeat_decision(store):
    driver = Jobs()
    session = fresh(store, driver).session
    session.start_plan(plan(SUBMIT), {"shot": "sh10"})
    session.jump_to(0)
    assert len(driver.executed) == 1
    return session.state.question_id, driver.executed[0].attempt_id


def test_reopened_consent_cannot_submit_changed_input(store):
    """Reject saved permission to repeat when inputs have changed."""
    question, _ = repeat_decision(store)
    session = fresh(store, Jobs()).session
    session.bind({"shot": "sh20"})
    worker = fresh(store, Jobs()).session
    with pytest.raises(ValueError, match="changed"):
        worker.answer(True, question_id=question)
    assert not worker.tracker.driver.executed


def test_receipt_arriving_while_closed_prevents_repeat(store):
    """Use receipts received while closed to avoid duplicate submissions."""
    question, attempt = repeat_decision(store)
    service = Jobs()
    service.receipt = StepReceipt(attempt, {"shot": "sh10"}, frozenset())
    worker = fresh(store, service).session
    assert worker.state.question_id == question
    worker.answer(True, question_id=question)
    assert not service.executed
    persisted = fresh(store, Jobs()).session.state
    assert persisted.status == "done"
    assert persisted.attempts[0]["id"] == attempt


@pytest.mark.parametrize(
    "event", [Fact.of("failed", job="texture"), Fact.of("finished", job="other")]
)
def test_wrong_job_or_failure_never_releases_wait(store, event):
    """Keep waiting when the reported job failed or has a different ID."""
    initial = fresh(store).session
    initial.start_plan(plan(Step("inspect", requires=frozenset({SAVED}))))
    worker = fresh(store).session
    worker.reconcile(ObservedState(facts=frozenset({event})))
    assert fresh(store).session.state.status == "waiting"
    worker.reconcile(ObservedState(facts=frozenset({SAVED})))
    assert fresh(store).session.state.question.kind == "resume_offer"
    assert not worker.tracker.driver.executed


def test_rejected_revision_keeps_its_diagnostic(review):
    """Restore the explanation for rejecting a revision."""
    initial = review().propose("go")
    rejected = [i for i, step in enumerate(initial.plan.steps, 1) if 2 in step.intent_indices]
    replacement = "synchronize the quantum toaster"
    tools = PlanTools(review())
    tools.revise_plan(rejected, replacement, [*INTENTS[:2], replacement])
    expected = tools.show_plan()["issues"]
    assert expected[0]["details"]["intent"] == replacement
    assert any(issue["code"] == "partial_coverage" for issue in expected)
    worker = PlanTools(review())
    assert worker.show_plan()["issues"] == expected
    assert worker.plan_status()["issues"] == expected
    assert not worker.session.tracker.driver.executed


def test_mcp_reconnect_reads_current_progress_without_replaying_events(store):
    """Read current progress on MCP reconnect without replaying old events."""
    pytest.importorskip("mcp")
    from mcp.client import Client

    from clew import AuthoringTools
    from clew.mcp_server import build_server
    from test_mcp_plan_resources import CURRENT, STATUS, read

    service = FakeDriver()

    def worker():
        return fresh(store, service, steps=(OPEN, CONFIRM))

    tools = worker()
    tools.session.tracker.stepwise = True
    tools.configure_auto_run(0)
    proposal = tools.propose_plan("open project then confirm project")["plan"]

    async def snapshot():
        server = build_server(AuthoringTools(), plan=worker())
        async with Client(server) as client:
            full = await read(client, CURRENT)
            compact = await read(client, STATUS)
            assert full["plan"]["id"] == compact["plan"]["id"] == proposal["id"]
            assert full["plan"]["current_step"] == compact["plan"]["current_step"]
            assert not full["events"] and not compact["events"]
            return full["plan"]

    assert asyncio.run(snapshot()) == proposal
    another = worker()
    another.approve_plan(run_through=False)
    another.advance_plan()
    saved = store.load(CHAT).token
    assert asyncio.run(snapshot())["current_step"] == 2
    assert store.load(CHAT).token == saved
    assert len(service.executed) == 1


def test_mcp_resubscribe_after_missing_a_change(store):
    """Recover missed changes when an MCP client subscribes again."""
    pytest.importorskip("mcp")
    from mcp.client import Client
    from mcp.server import MCPServer

    from clew.mcp_server import register_book
    from test_mcp_plan_resources import next_change, read

    uri = "clew://plans/versions"
    service = FakeDriver()
    writer = durable_book(store, service)
    pid = writer.propose("open project")["plan"]["id"]

    def launch():
        server = MCPServer("worker")
        register_book(server, durable_book(store, service))
        return server

    async def reconnect():
        async with Client(launch()) as client:
            previous = await read(client, uri)
        question = writer.open(pid).continue_at_step(1)["plan"]["question"]
        async with (
            Client(launch()) as client,
            client.listen(resource_subscriptions=[uri]) as updates,
        ):
            latest = await read(client, uri)
            assert previous[pid] != latest[pid] == writer.versions()[pid]
            writer.open(pid).answer_plan(False, question["id"])
            await next_change(updates, uri)
            current = await read(client, uri)
            assert latest[pid] != current[pid] == writer.versions()[pid]

    asyncio.run(reconnect())
    assert len(service.executed) == 1
