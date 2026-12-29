"""``OverlayController``: the toolkit-independent base for bring-your-own playback widgets."""

from __future__ import annotations

from clew.playback import CUE_COLORS, OverlayController, OverlayView, Player
from fakes_playback import FakeHost, demo_scenario


class MinimalWidget:
    """A bring-your-own widget: no toolkit, only the controller's actions and view."""

    def __init__(self, controller: OverlayController) -> None:
        """Subscribe to ``controller`` and record every view it renders."""
        self.controller = controller
        self.renders: list[OverlayView] = []
        controller.subscribe(self.render)

    def render(self) -> None:
        """Record the controller's current view."""
        self.renders.append(self.controller.view())

    # What a button / field / row of a real widget would call:
    def click_primary(self) -> None:
        """Press the primary button."""
        self.controller.primary()

    def click_previous(self) -> None:
        """Press the previous button."""
        self.controller.previous()

    def type_search_and_enter(self, text: str) -> bool:
        """Search for ``text`` and load the match, returning whether one was found."""
        return self.controller.load_match(text)

    def click_row(self, index: int) -> None:
        """Click the step row at ``index``."""
        self.controller.jump_to_step(index)


def _make() -> tuple[FakeHost, OverlayController]:
    host = FakeHost()

    return host, OverlayController(Player(host))


def test_view_before_loading_a_scenario() -> None:
    """Render a usable idle view before a scenario is selected."""
    _host, controller = _make()
    view = controller.view()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ("demo",) == view.scenarios
    assert view.scenario is None
    assert (view.primary_label, view.primary_enabled, view.previous_enabled) == (
        "Start",
        False,
        False,
    )
    assert () == view.steps


def test_custom_widget_plays_a_scenario_through_the_controller_only() -> None:
    """Drive playback from a custom widget using only the controller API."""
    host, controller = _make()
    # NOTE: `MinimalWidget` is a plain class that draws nothing, so it cannot have a tooltip.
    widget = MinimalWidget(controller)
    assert widget.type_search_and_enter("DEM")  # partial, case-insensitive
    view = controller.view()
    assert view.scenario == "demo" and view.primary_label == "Start" and view.primary_enabled
    assert len(view.steps) == 4 and not any(row.expanded for row in view.steps)

    widget.click_primary()
    view = controller.view()
    assert view.primary_label == "Next" and view.previous_enabled
    assert ["pick"] == host.executed
    assert widget.renders, "the widget is told about every change"

    widget.click_primary()
    assert ["pick", "filter"] == host.executed
    widget.click_previous()
    assert ["pick"] == host.executed
    widget.click_row(3)  # forward jump runs every intervening step
    assert ["pick", "filter", "open", "review"] == host.executed
    done = controller.view()
    assert "Restart" == done.primary_label
    widget.click_primary()  # Restart plays again
    assert controller.view().primary_label in ("Next", "Restart")


def test_current_step_is_expanded_with_action_and_explanation_cues() -> None:
    """Present both the action and its explanation on the expanded current step."""
    _host, controller = _make()
    controller.load_match("demo")
    controller.primary()
    view = controller.view()
    current = [row for row in view.steps if row.current]
    assert len(current) == 1 and current[0].expanded
    assert all(not row.expanded for row in view.steps if not row.current)
    cue = current[0].cues[0]
    assert (cue.kind, cue.label, cue.color) == ("action", "Do", CUE_COLORS["action"])
    assert cue.text and cue.target


def test_search_ranks_exact_then_prefix_then_contains() -> None:
    """Order scenario matches by exact name, prefix and then substring."""
    host = FakeHost(
        scenarios=[
            demo_scenario("Add a review note"),
            demo_scenario("Review a version"),
            demo_scenario("review"),
        ]
    )
    controller = OverlayController(Player(host))
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert ["review", "Review a version", "Add a review note"] == controller.search("review")
    assert ["Add a review note"] == controller.search("note review")
    assert [] == controller.search("zzz")


def test_no_match_reports_through_the_player_message() -> None:
    """Explain an unsuccessful search through the player message."""
    _host, controller = _make()
    # wanna-split: ignore[WS204]  # the assertions are the test
    assert controller.load_match("nothing like this") is False
    assert controller.view().message
    assert controller.load_match("") is False


def test_autoplay_and_tick_are_controller_actions() -> None:
    """Allow the controller to start autoplay and advance its clock."""
    host, controller = _make()
    controller.load_match("demo")
    controller.primary()
    controller.set_autoplay(True, 8.0)
    view = controller.view()
    assert view.autoplay and view.speed == 8.0

    for _ in range(40):
        controller.tick(1.0)

    assert ["pick", "filter", "open", "review"] == host.executed
    assert "Restart" == controller.view().primary_label
