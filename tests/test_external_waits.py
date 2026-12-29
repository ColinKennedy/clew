"""Host-side routing tests with real sessions and a shared observed surface."""

from __future__ import annotations

from typing import TYPE_CHECKING

from checks import present

if TYPE_CHECKING:
    from clew.external_waits import WaitReadiness
    from clew.plugins import Driver


from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from clew.external_waits import ExternalWaits
from clew.model import Fact, ObservedState, Step
from clew.planning import Plan, PlannedStep, Planner, StepKind, StepRole
from clew.plugins import GapFillResult
from clew.session import Proposal, Session
from clew.tracking import PlanStatus, PlanTracker

SAVED = Fact.of("finished", job="texture")


class ExternalWaitRoutingTest(TestCase):
    """Test routing of one external result among several waiting plans."""

    def setUp(self) -> None:
        """Register two sessions waiting on the same save, focused on the first."""
        self.executed: list[str] = []
        self.observed = ObservedState()
        self.driver = SimpleNamespace(
            execute=lambda step: self.executed.append(step.id),
            observe=lambda: self.observed,
        )
        self.routing = ExternalWaits()
        self.first = waiting_session(self.driver, "first")
        self.second = waiting_session(self.driver, "second")
        self.routing.register("first", 1, self.first)
        self.routing.register("second", 1, self.second)
        self.routing.focus("first")

    def publish_save(self) -> tuple[WaitReadiness, ...]:
        """Make the save visible and refresh the waiting plans."""
        self.observed = ObservedState(facts=frozenset({SAVED}))

        return self.routing.refresh(self.routing.refresh_ticket(), self.observed)

    def test_one_observation_readies_both_plans_and_only_owner_runs(self) -> None:
        """Mark both plans ready while letting only the focused one advance."""
        self.routing.set_auto_continue("first", True)
        self.routing.set_auto_continue("second", True)
        first, second = self.publish_save()
        self.assertTrue(first.ready and second.ready)
        self.assertTrue(first.owns_surface)
        self.assertFalse(second.owns_surface)
        self.assertEqual(self.executed, ["first"])
        self.assertEqual(present(self.second.state).status, PlanStatus.WAITING)
        self.assertEqual(self.routing.continue_plan(second), [])
        self.routing.focus("second")
        self.assertEqual(self.routing.continue_plan(second), [])
        self.publish_save()
        self.assertEqual(self.executed, ["first", "second"])

    def test_manual_default_rechecks_current_observations(self) -> None:
        """Reobserve the UI before accepting a manual continuation."""
        first, _ = self.publish_save()
        self.assertEqual(self.executed, [])
        self.observed = ObservedState()
        self.routing.continue_plan(first)
        self.assertEqual(self.executed, [])
        first, _ = self.publish_save()
        self.routing.continue_plan(first)
        self.assertEqual(self.executed, ["first"])

    def test_revision_replaces_queued_refresh_and_old_manual_offer(self) -> None:
        """Invalidate queued updates and offers when a plan is revised."""
        first, _ = self.publish_save()
        ticket = self.routing.refresh_ticket()
        self.observed = ObservedState()
        replacement = waiting_session(self.driver, "replacement")
        self.routing.register("first", 2, replacement)
        self.routing.set_auto_continue("first", True)
        self.observed = ObservedState(facts=frozenset({SAVED}))
        self.assertEqual(self.routing.refresh(ticket, self.observed), ())
        self.assertEqual(self.routing.continue_plan(first), [])
        self.assertEqual(self.executed, [])
        self.publish_save()
        self.assertEqual(self.executed, ["replacement"])

    def _session_waiting_to_register(self) -> Session:
        """Start a registration plan that waits for the texture to be saved."""
        step = Step("register", requires=frozenset({SAVED}), action="register the texture")
        planned = PlannedStep(
            StepKind.GUIDED,
            StepRole.MATCH,
            "register the texture",
            (0,),
            step=step,
        )
        planner = Mock(spec=Planner, replan=lambda plan, rejected, observed, **options: plan)
        session = Session(planner, PlanTracker(self.driver), SimpleNamespace())
        session.start_plan(Plan(("register the texture",), (planned,), 0))
        self.assertEqual(present(session.state).status, PlanStatus.WAITING)

        return session

    def test_session_review_and_approval_reroute_the_wait(self) -> None:
        """Route external readiness to the correct plan through review and approval."""
        session = self._session_waiting_to_register()
        self.routing.register("first", 2, session)
        self.routing.set_auto_continue("first", True)
        proposal = session.revise([])
        self.assertIsNotNone(session.proposal)
        self.assertEqual(present(session.state).status, PlanStatus.PAUSED)
        (second,) = self.publish_save()
        self.assertEqual(second.plan_id, "second")
        self.assertEqual(self.executed, [])

        pending = self.routing.refresh_ticket()
        self.observed = ObservedState()
        session.approve()
        self.assertEqual(present(session.state).status, PlanStatus.WAITING, proposal.plan.steps)
        self.routing.register("first", 3, session)
        self.observed = ObservedState(facts=frozenset({SAVED}))
        self.assertEqual(self.routing.refresh(pending, self.observed), ())
        self.assertEqual(self.executed, [])
        current, _ = self.publish_save()
        self.assertEqual(current.revision, 3)
        self.assertEqual(self.executed, ["register"])

    def test_newer_refresh_supersedes_older_and_duplicate_callbacks(self) -> None:
        """Ignore obsolete refreshes and duplicate notifications."""
        self.routing.set_auto_continue("first", True)
        old = self.routing.refresh_ticket()
        latest = self.routing.refresh_ticket()
        self.routing.refresh(latest, self.observed)
        self.observed = ObservedState(facts=frozenset({SAVED}))
        self.assertEqual(self.routing.refresh(old, self.observed), ())
        self.assertEqual(self.routing.refresh(latest, self.observed), ())
        self.assertEqual(self.executed, [])

    def test_replaced_session_state_invalidates_refresh_and_manual_offer(self) -> None:
        """Invalidate previous offers when a session's tracker state is replaced."""
        first, _ = self.publish_save()
        ticket = self.routing.refresh_ticket()
        self.observed = ObservedState()
        self.first.state = waiting_session(self.driver, "different").state
        self.observed = ObservedState(facts=frozenset({SAVED}))
        self.assertEqual(self.routing.refresh(ticket, self.observed)[0].plan_id, "second")
        self.assertEqual(self.routing.continue_plan(first), [])
        self.assertEqual(self.executed, [])

    def test_partial_native_tick_does_not_hide_a_disappeared_requirement(self) -> None:
        """Detect a lost prerequisite during a partial native update."""
        exported = Fact.of("finished", job="export")
        session = waiting_session(self.driver, "replacement", exported)
        self.routing.register("first", 2, session)
        self.observed = ObservedState(facts=frozenset({exported}))
        session.advance()
        self.assertEqual(present(session.state).waiting_for, {SAVED})
        first, _ = self.publish_save()
        self.assertFalse(first.ready)
        self.assertEqual(self.executed, [])

    def test_plan_under_review_is_ineligible_for_auto_continue(self) -> None:
        """Suspend automatic continuation while the user reviews a plan."""
        self.routing.set_auto_continue("first", True)
        self.first.proposal = Mock(spec=Proposal)
        (second,) = self.publish_save()
        self.assertTrue(second.ready)
        self.assertEqual(self.executed, [])

    def test_deferred_gap_waits_for_external_fact_before_retrying(self) -> None:
        """Retry a deferred fill only after observing the external fact."""
        indexed = Fact.of("indexed", version="texture-v2")
        calls = []

        def fill(required: frozenset[Fact], intent: str, pins: object) -> GapFillResult:
            calls.append(required)

            if SAVED not in self.observed.facts:
                return GapFillResult(False, defer_until=frozenset({SAVED}))

            self.observed = ObservedState(facts=self.observed.facts | {indexed})

            return GapFillResult(True)

        step = Step("register", requires=frozenset({indexed}))
        planned = PlannedStep(StepKind.GUIDED, StepRole.MATCH, "register", (), "asset", step)
        session = Session(Mock(spec=Planner), PlanTracker(self.driver), SimpleNamespace(fill=fill))
        session.start_plan(Plan((), (planned,), 0))
        self.assertEqual(present(session.state).status, PlanStatus.WAITING)
        self.assertFalse(present(session.state).waiting_for)
        self.routing.register("first", 2, session)
        self.routing.set_auto_continue("first", True)
        first, _ = self.routing.refresh(self.routing.refresh_ticket(), self.observed)
        self.assertFalse(first.ready)
        self.assertEqual(calls, [{indexed}])
        first, _ = self.publish_save()
        self.assertTrue(first.ready)
        self.assertEqual(calls, [{indexed}, {indexed}])
        self.assertEqual(self.executed, ["register"])


def waiting_session(driver: Driver, action: str, *other_facts: Fact) -> Session:
    """Start a one-step plan that requires the save and ``other_facts``."""
    step = Step(action, requires=frozenset({SAVED, *other_facts}))
    plan = Plan((), (PlannedStep(StepKind.GUIDED, StepRole.MATCH, action, (), "asset", step),), 0)
    session = Session(Mock(spec=Planner), PlanTracker(driver), SimpleNamespace())
    session.start_plan(plan)

    return session
