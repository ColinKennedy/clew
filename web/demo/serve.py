"""Host demo: serves demo/index.html plus the bridge, driven by the real ``Player``.

Run from the repo root:  uv run python web/demo/serve.py [--port 8765]

``DemoHost`` is a small in-memory ``HostPlugin``: its driver tracks which widgets are visible
and which facts hold, over a tiny scenario library built in code. The bridge ticks the
``Player`` so autoplay works in the browser.
"""

from __future__ import annotations

import argparse
import threading
from collections.abc import Mapping
from pathlib import Path

from clew.bridge import BridgeServer
from clew.model import Fact, ObservedState, Scenario, Step, Target
from clew.playback import Player
from clew.playback.host import ActionAnimator, Checkpoint
from clew.plugins import Driver

WEB = Path(__file__).resolve().parent.parent

FILE_SELECTED = Fact.of("selected", file="Budget")
OPENED = Fact.of("opened", file="Budget")


class DemoDriver:
    """In-memory driver: applies each step's results to an ``ObservedState``."""

    def __init__(self) -> None:
        """Start with the three demo panels and nothing run."""
        self.state = ObservedState(visible=frozenset({"file_list", "file_detail", "notes"}))
        self.executed: list[Step] = []

    def execute(self, step: Step) -> None:
        """Add the step's results to the facts and record it."""
        self.state = ObservedState(
            visible=self.state.visible,
            collapsed=self.state.collapsed,
            facts=self.state.facts | step.results_in,
        )
        self.executed.append(step)

    def observe(self) -> ObservedState:
        """Return the current demo screen."""
        return self.state


class DemoHost:
    """A ``HostPlugin`` over a few scenarios built in code, with no animations."""

    animator: ActionAnimator | None = None

    def __init__(self) -> None:
        """Load the demo scenarios and create their driver."""
        self.library = {s.name: s for s in demo_scenarios()}
        self._driver = DemoDriver()

    @property
    def driver(self) -> Driver:
        """Return the demo driver."""
        return self._driver

    def scenarios(self) -> Mapping[str, Scenario]:
        """Return the demo scenarios."""
        return self.library

    def bindings(self, scenario: Scenario) -> Mapping[str, object]:
        """Supply no slot values."""
        return {}

    def setup(self, scenario: Scenario) -> None:
        """Reset the screen to the scenario's starting widgets."""
        self._driver.state = ObservedState(visible=scenario.start)
        self._driver.executed.clear()

    def capture(self) -> Checkpoint:
        """Save the screen and how many steps have run."""
        return (self._driver.state, len(self._driver.executed))

    def restore(self, token: Checkpoint) -> None:
        """Return to a captured screen and forget the later steps."""
        if not isinstance(token, tuple):
            raise TypeError(f"The checkpoint must be a tuple, not {type(token).__name__}.")

        self._driver.state, count = token
        del self._driver.executed[count:]


def demo_scenarios() -> list[Scenario]:
    """Build the demo scenarios that pick, open and approve a file."""
    pick = Step(
        "pick",
        results_in=frozenset({FILE_SELECTED}),
        action="Select Budget in the file list",
        action_target=Target.parse("file_list"),
    )
    open_ = Step(
        "open",
        requires=frozenset({FILE_SELECTED}),
        results_in=frozenset({OPENED}),
        action="Open the version history",
        action_target=Target.parse("file_detail"),
    )
    note = Step(
        "note",
        requires=frozenset({OPENED}),
        results_in=frozenset({Fact.of("noted", file="Budget")}),
        action="Type a note",
        action_target=Target.parse("notes"),
    )
    approve = Step(
        "approve",
        requires=frozenset({OPENED}),
        results_in=frozenset({Fact.of("approved", file="Budget")}),
        action="Approve the version",
        action_target=Target.parse("notes"),
    )
    start = frozenset({"file_list", "file_detail", "notes"})

    return [
        Scenario("Open a file", (pick, open_, note), start=start),
        Scenario("Review a version", (pick, open_, approve), start=start),
    ]


def _make_bridge() -> BridgeServer:
    """Build the demo's bridge server from the command line."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()
    bridge = BridgeServer(Player(DemoHost()), port=args.port, static_dir=WEB, tick_interval=0.2)

    return bridge


def main() -> None:
    """Serve the demo player until interrupted."""
    bridge = _make_bridge()
    bridge.start()
    print(f"Open {bridge.url}/demo/index.html?token={bridge.token}", flush=True)

    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        bridge.stop()


if __name__ == "__main__":
    main()
