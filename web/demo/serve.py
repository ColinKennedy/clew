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

SHOT = Fact.of("selected", shot="sh010")
OPENED = Fact.of("opened", shot="sh010")


def demo_scenarios() -> list[Scenario]:
    pick = Step(
        "pick",
        results_in=frozenset({SHOT}),
        action="Select a shot in the list",
        action_target=Target.parse("shot_list"),
    )
    open_ = Step(
        "open",
        requires=frozenset({SHOT}),
        results_in=frozenset({OPENED}),
        action="Open the shot detail",
        action_target=Target.parse("shot_detail"),
    )
    note = Step(
        "note",
        requires=frozenset({OPENED}),
        results_in=frozenset({Fact.of("noted", shot="sh010")}),
        action="Type a note",
        action_target=Target.parse("notes"),
    )
    approve = Step(
        "approve",
        requires=frozenset({OPENED}),
        results_in=frozenset({Fact.of("approved", shot="sh010")}),
        action="Approve the version",
        action_target=Target.parse("notes"),
    )
    start = frozenset({"shot_list", "shot_detail", "notes"})
    return [
        Scenario("Open a shot", (pick, open_, note), start=start),
        Scenario("Review a version", (pick, open_, approve), start=start),
    ]


class DemoDriver:
    """In-memory driver: applies each step's results to an ``ObservedState``."""

    def __init__(self) -> None:
        self.state = ObservedState(visible=frozenset({"shot_list", "shot_detail", "notes"}))
        self.executed: list[Step] = []

    def execute(self, step: Step) -> None:
        self.state = ObservedState(
            visible=self.state.visible,
            collapsed=self.state.collapsed,
            facts=self.state.facts | step.results_in,
        )
        self.executed.append(step)

    def observe(self) -> ObservedState:
        return self.state


class DemoHost:
    """A ``HostPlugin`` over a few scenarios built in code, with no animations."""

    animator: ActionAnimator | None = None

    def __init__(self) -> None:
        self.library = {s.name: s for s in demo_scenarios()}
        self._driver = DemoDriver()

    @property
    def driver(self) -> Driver:
        return self._driver

    def scenarios(self) -> Mapping[str, Scenario]:
        return self.library

    def bindings(self, scenario: Scenario) -> Mapping[str, object]:
        return {}

    def setup(self, scenario: Scenario) -> None:
        self._driver.state = ObservedState(visible=scenario.start)
        self._driver.executed.clear()

    def capture(self) -> Checkpoint:
        return (self._driver.state, len(self._driver.executed))

    def restore(self, token: Checkpoint) -> None:
        assert isinstance(token, tuple)
        self._driver.state, count = token
        del self._driver.executed[count:]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()
    bridge = BridgeServer(Player(DemoHost()), port=args.port, static_dir=WEB, tick_interval=0.2)
    bridge.start()
    print(f"Open {bridge.url}/demo/index.html?token={bridge.token}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        bridge.stop()


if __name__ == "__main__":
    main()
