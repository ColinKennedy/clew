"""Test that an authored wait for an outside result pauses and resumes a plan."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest import TestCase

if TYPE_CHECKING:
    from clew import Scenario

from clew import Fact, ObservedState, Vocabulary
from clew.loader import parse_scenario
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.tracking import EventKind, PlanStatus, PlanTracker, TrackerState
from clew.writer import render_layout

FEATURE = """\
Feature: Texture handoff
  Scenario: Observe a save
    # step: wait-for-save
    Then the current edit has a saved texture
    And the saved texture has a thumbnail
    # step: register
    Given the current edit has a saved texture
    When the user registers it
"""
LAYOUT = """\
start: [asset]
steps:
  wait-for-save:
    perform: wait
  register:
    action: asset/register
"""
SAVED = Fact.of("saved_texture")
THUMBNAIL = Fact.of("texture_thumbnail")


class AuthoredWaitTest(TestCase):
    """Check an authored wait step through parsing, tracking and resuming."""

    def _parse_wait_scenario(self) -> Scenario:
        """Parse the texture scenario and check that its wait survives rewriting."""
        vocabulary = Vocabulary(
            (
                ("the current edit has a saved texture", "saved_texture()"),
                ("the saved texture has a thumbnail", "texture_thumbnail()"),
            )
        )
        scenario = parse_scenario(FEATURE, LAYOUT, name="texture", vocabulary=vocabulary)
        written = render_layout(scenario, "texture.feature")
        self.assertIn("perform: wait", written)

        return scenario

    def test_wait_is_observed_or_skipped_without_executing(self) -> None:
        """Observe an authored wait without dispatching it as an action."""
        scenario = self._parse_wait_scenario()
        plan = Plan(
            (),
            tuple(
                PlannedStep(StepKind.GUIDED, StepRole.MATCH, step.id, (), "texture", step)
                for step in scenario.steps
            ),
            0,
        )

        for skip in (False, True):
            with self.subTest(skip=skip):
                facts: set[Fact] = set()
                executed: list[str] = []
                driver = SimpleNamespace(
                    observe=lambda facts=facts: ObservedState(facts=frozenset(facts)),
                    execute=lambda step, executed=executed: executed.append(step.id),
                )
                tracker = PlanTracker(driver, library={"texture": scenario})
                state = tracker.start(plan)
                tracker.run(state)
                self.assertEqual(state.status, PlanStatus.WAITING)
                self.assertEqual(state.waiting_for, {SAVED, THUMBNAIL})
                self.assertEqual(executed, [])
                state = TrackerState.from_dict(state.to_dict())

                if skip:
                    events = tracker.jump(state, 1)
                    self.assertEqual(events[0].kind, EventKind.SKIPPED)
                    self.assertEqual(events[-1].kind, EventKind.NEEDS_GAP_FILL)
                    self.assertEqual(events[-1].facts, {SAVED})
                    self.assertEqual(executed, [])
                    facts.add(SAVED)
                    tracker.gap_done(state)
                else:
                    facts.add(SAVED)
                    self.assertEqual(tracker.tick(state), [])
                    self.assertEqual(state.status, PlanStatus.WAITING)
                    self.assertEqual(executed, [])
                    facts.clear()
                    facts.add(THUMBNAIL)
                    self.assertEqual(tracker.tick(state), [])
                    self.assertEqual(state.status, PlanStatus.WAITING)
                    facts.add(SAVED)
                    self.assertEqual(tracker.tick(state)[0].kind, EventKind.RESUME_OFFERED)
                    tracker.answer(state, True)

                tracker.run(state)
                self.assertEqual(executed, ["register"])
                self.assertEqual(state.status, PlanStatus.DONE)
