"""Toolkit-independent controls and view model for a playback widget (PLAN.md C8).

clewkit ships default widgets (``clew.overlay.qt.PlayerOverlay``, and the browser overlay under
``web/``), but a host with its own UI toolkit or house style can bring its own widget instead.
:class:`OverlayController` is the base to build it on: it holds everything a widget does *except
drawing*. The widget only

1. calls the controller's actions from its buttons and fields, and
2. re-renders from :meth:`OverlayController.view` whenever the controller reports a change.

Nothing here imports a UI toolkit or any host code::

    controller = OverlayController(Player(my_host))
    controller.subscribe(lambda: my_widget.render(controller.view()))
    my_start_button.on_click(controller.primary)
    my_prev_button.on_click(controller.previous)
    my_search_box.on_enter(lambda text: controller.load_match(text))
    my_step_row.on_click(lambda i: controller.jump_to_step(i))
    my_timer.every(0.1, controller.tick)     # autoplay and animations need a clock

``view()`` is a plain frozen dataclass, so a widget can be tested without a display. The action and
explanation cues on each step (what to do, where to look) are in ``StepRow.cues``;
``CUE_COLORS`` holds
the colours the default widgets use for them, and the current step is the row with
``expanded=True``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from clew.playback.player import AutoplayCommand, Player, PlayerState, StepData

__all__ = ["CUE_COLORS", "CUE_LABELS", "Cue", "OverlayController", "OverlayView", "StepRow"]

# Action: what the user does. Explanation: where to look. Colors match the outlines hosts draw.
CUE_COLORS = {"action": "#3278cc", "explanation": "#d97c23"}
CUE_LABELS = {"action": "Do", "explanation": "Look"}
_PRE_START = ("idle", "ready", "done")


@dataclass(frozen=True)
class Cue:
    """One action (``kind="action"``) or explanation (``kind="explanation"``, where to look) cue."""

    kind: str
    label: str
    text: str
    target: str
    color: str


@dataclass(frozen=True)
class StepRow:
    """One step as the overlay lists it."""
    index: int
    title: str
    status: str
    current: bool
    expanded: bool
    """True for the current step: show its ``cues`` indented under it, like a tree view."""
    cues: tuple[Cue, ...]


@dataclass(frozen=True)
class OverlayView:
    """Everything a playback widget needs to draw itself."""
    title: str
    status: str
    scenarios: tuple[str, ...]
    """All scenario names (use :meth:`OverlayController.search` to filter them)."""
    scenario: str | None
    primary_label: str
    """"Start", "Next" or "Restart"."""
    primary_enabled: bool
    previous_enabled: bool
    steps: tuple[StepRow, ...]
    autoplay: bool
    speed: float
    question: str | None
    """When not None, show it with Yes / No buttons wired to ``OverlayController.answer``."""
    message: str | None


class OverlayController:
    """The controls of a playback widget, without any drawing. See the module docstring."""

    def __init__(self, player: Player) -> None:
        """Watch ``player`` so that listeners hear about its changes."""
        self.player = player
        self._listeners: list[Callable[[], None]] = []
        player.subscribe(self._changed)

    # ------------------------------------------------------------------ observing

    def subscribe(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` (no arguments) after every change; re-render from :meth:`view`."""
        self._listeners.append(callback)

    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()

    def state(self) -> PlayerState:
        """The player's raw state dict (the schema in ``clew.playback.player``)."""
        return self.player.state()

    def view(self) -> OverlayView:
        """Everything a widget needs to draw itself, derived from the player's state."""
        state = self.player.state()
        scenario = state["scenario"]
        status = state["status"]
        index = state["index"]
        current = index if status == "animating" else index - 1

        if status in _PRE_START and status != "done":
            current = -1

        rows = tuple(_row(i, entry, current) for i, entry in enumerate(state["steps"]))
        question = state["question"]
        message = state["message"]

        return OverlayView(
            title=f"{scenario or 'Scenario player'}  [{status}]",
            status=status,
            scenarios=tuple(state["scenarios"]),
            scenario=scenario,
            primary_label=_primary_label(status),
            primary_enabled=scenario is not None and status != "asking",
            previous_enabled=scenario is not None and index > 0,
            steps=rows,
            autoplay=state["autoplay"],
            speed=state["speed"],
            question=question,
            message=message,
        )

    # ------------------------------------------------------------------ actions

    def primary(self) -> None:
        """The Start / Next / Restart button: Start or Restart when idle or done, else Next."""
        status = self.player.state()["status"]
        self.player.command({"op": "start" if status in _PRE_START else "next"})

    def previous(self) -> None:
        """Go back one step."""
        self.player.command({"op": "previous"})

    def jump_to_step(self, index: int) -> None:
        """Make ``index`` (a 0-based step row) the step just completed.

        Forward jumps run every step in between.
        """
        self.player.command({"op": "jump", "index": index + 1})

    def set_autoplay(self, on: bool, speed: float | None = None) -> None:
        """Turn autoplay on or off, optionally changing its speed."""
        cmd: AutoplayCommand = {"op": "autoplay", "on": on}

        if speed is not None:  # colint: ignore[API-006] - zero differs from None
            cmd["speed"] = speed

        self.player.command(cmd)

    def answer(self, yes: bool) -> None:
        """Answer the player's open question."""
        self.player.command({"op": "answer", "yes": yes})

    def stop(self) -> None:
        """Stop playback."""
        self.player.command({"op": "stop"})

    def search(self, query: str) -> list[str]:
        """Find scenario names containing every word of ``query``, ignoring case.

        Best first: an exact name, then names starting with the query, then the rest.
        """
        words = query.casefold().split()
        names = [n for n in self.view().scenarios if all(w in n.casefold() for w in words)]
        needle = query.strip().casefold()

        return sorted(
            names, key=lambda n: (n.casefold() != needle, not n.casefold().startswith(needle))
        )

    def load_match(self, text: str) -> bool:
        """Load the scenario named ``text`` (exact, else the best ``search`` match).

        Returns False, with the player's message set, when nothing matches.
        """
        matches = self.search(text) if text.strip() else []

        if not matches:
            self.player.command({"op": "load", "name": text.strip()})  # reports "no such scenario"

            return False

        if matches[0] == self.player.state()["scenario"]:
            # Already loaded: re-picking it (a stray activation, or focus leaving the search box)
            # must not throw away the user's place. Restart is the way to start over.
            return True

        self.player.command({"op": "load", "name": matches[0]})

        return True

    def tick(self, dt: float) -> None:
        """Advance autoplay and animations by ``dt`` seconds. The widget or host owns the clock."""
        self.player.tick(dt)


def _primary_label(status: str) -> str:
    if status == "done":
        return "Restart"

    return "Start" if status in _PRE_START else "Next"


def _cues(entry: StepData) -> list[Cue]:
    """Build the step's action and explanation cues, skipping absent ones."""
    cues: list[Cue] = []

    for kind in ("action", "explanation"):
        cue = entry["action"] if kind == "action" else entry["explanation"]

        if cue is not None:
            cues.append(
                Cue(
                    kind=kind,
                    label=CUE_LABELS[kind],
                    text=cue["tip"],
                    target=cue["target"],
                    color=CUE_COLORS[kind],
                )
            )

    return cues


def _row(index: int, entry: StepData, current: int) -> StepRow:
    cues = _cues(entry)

    return StepRow(
        index=index,
        title=entry["title"],
        status=entry["status"],
        current=index == current,
        expanded=index == current,
        cues=tuple(cues),
    )
