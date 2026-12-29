"""Returning to a render setup restores the screen while the farm stays live."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from checks import record
from clew import ObservedState, PlanTools, Step, Target
from clew.model import Scenario
from clew.planning import Planner
from clew.session import Session
from clew.tracking import PlanTracker
from fakes import FakeDriver, FakeGapFiller
from test_repeat_guard import SUBMIT, plan


class RenderHost(FakeDriver):
    """Keep the live job queue outside the host's saved UI state."""

    def __init__(self, collapsed: frozenset[str]) -> None:
        """Start with render panels, with ``collapsed`` ones closed."""
        super().__init__(
            ObservedState(
                visible=frozenset({"shots", "versions", "render", "notes"}),
                collapsed=collapsed,
                placed={"render": "versions"},
            )
        )
        self.views: dict[str, ObservedState] = {}
        self.jobs: list[str] = []

    def execute(self, step: Step) -> None:
        """Run the step and set the selection that it leads to."""
        super().execute(step)
        selection = dict(self.state.selection)

        if step.id == "open":
            selection = {"shot": "sh0030"}
        elif step.id == "version":
            selection["version"] = "v004"
        elif step.id == "configure":
            selection.update(preset="final", frames="1001-1050")
        elif step.id == "submit":
            self.jobs.append("queued")
        elif step.id == "other":
            selection = {"shot": "sh0090"}

        self.state = replace(self.state, selection=selection)

    def capture_view(self) -> str:
        """Save the current screen and return its handle."""
        handle = str(len(self.executed))
        self.views[handle] = self.state

        return handle

    def restore_view(self, handle: str) -> None:
        """Return to a saved screen."""
        self.state = self.views[handle]

    def release_view(self, handle: str) -> None:
        """Forget a saved screen."""
        del self.views[handle]


@pytest.mark.parametrize("collapsed", [frozenset(), frozenset({"render", "notes"})])
def test_return_to_setup_after_submission_and_a_detour(collapsed: frozenset[str]) -> None:
    """Restore the earlier render setup after a detour without resubmitting the job."""
    host = RenderHost(collapsed)
    steps = (
        Step("open", action_target=Target("shots")),
        Step("version", action_target=Target("versions")),
        Step("configure", action_target=Target("render")),
        replace(SUBMIT, action="Submit render", repeat_message="Submit another render?"),
        Step("other", action_target=Target("shots")),
    )
    planner = Mock(
        spec=Planner,
        plan_request=lambda *args, **kwargs: plan(*steps),
        lib=SimpleNamespace(scenarios={"jobs": Scenario("jobs", steps)}),
    )
    tools = PlanTools(Session(planner, PlanTracker(host), FakeGapFiller(host), views=host))
    tools.propose_plan("Render sh0030 and open sh0090")
    completed = record(tools.approve_plan()["plan"])
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert "done" == completed["status"]
    assert {"shot": "sh0090"} == host.state.selection
    assert ["queued"] == host.jobs
    host.jobs[0] = "finished"
    host.state = replace(host.state, placed={"render": "shots"}, collapsed=frozenset({"render"}))

    for _ in range(2):
        restored = tools.call("restore_plan_view", {"step": 3})
        # wanna-split: ignore[WS204]  # these assertions are the test
        assert {"restored": 3} == restored["result"]
        assert restored["plan"] == completed
        assert {
            "shot": "sh0030",
            "version": "v004",
            "preset": "final",
            "frames": "1001-1050",
        } == host.state.selection
        # wanna-split: ignore[WS204]  # these assertions are the test
        assert {"render": "versions"} == host.state.placed
        assert host.state.collapsed == collapsed - {"render"}
        assert ["finished"] == host.jobs
        assert [step.id for step in host.executed] == [step.id for step in steps]

    retry = tools.call("continue_at_step", {"step": 4})
    assert "confirm_repeat" == record(retry["plan"])["question"]["kind"]
    assert ["finished"] == host.jobs
