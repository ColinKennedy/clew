"""Toolkit-independent scenario player (PLAN.md C8).

``Player`` walks a scenario step by step through a ``HostPlugin``. Before every advance it
observes the live host and applies ``PlanTracker`` rules (skip what is done, adapt to changes,
never break pins, ask when needed), so users can keep using the host while it plays.

Position: ``index`` is the number of steps completed (0..len(steps)). ``next`` completes one
step (skipped steps count) and ``previous`` / ``jump`` backwards restore the host checkpoint
captured before that point. ``jump(i)`` forwards runs every intervening step in order.

Shared command/state schema (JSON-serializable; the browser bridge implements the same one)::

    commands (``Player.command(cmd) -> state``; failures set ``state["message"]``):
      {"op": "list"}                                  refresh the scenario list
      {"op": "load", "name": str}
      {"op": "start"}                                 set up the host and run the first step
      {"op": "next"}                                  (finishes a running animation first)
      {"op": "previous"}
      {"op": "jump", "index": int}                    go to "index steps completed"
      {"op": "autoplay", "on": bool, "speed": float}  ``speed`` optional, > 0, default 1.0
      {"op": "answer", "yes": bool}                   answer the open question
      {"op": "stop"}                                  end playback; scenario stays loaded

    state (``Player.state()``)::
      {"scenarios": [str], "scenario": str | null,
       "steps": [{"id": str, "title": str,
                  "status": "pending|running|animating|done|skipped|adapted|error",
                  "action": {"target": str, "tip": str} | null,
                  "explanation": {"target": str, "tip": str} | null}],
       "index": int,
       "status": "idle|ready|playing|animating|waiting|asking|done|error",
       "autoplay": bool, "speed": float, "question": str | null, "message": str | null}

``action`` is what the user does on that step (the action target and its tip, falling back to
the action text); ``explanation`` is where to look (falling back to the look text). Either is
null when the step has none. An action-only step has no ``explanation`` entry: look at
the action target.

Time is host-driven: call ``tick(dt)`` periodically (seconds). It drives autoplay and polls
animation progress; the player never sleeps or owns a timer.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from clew.binding import resolve_bindings
from clew.model import Fact, ObservedState, Scenario, Screen, Step
from clew.planning import Plan, PlannedStep, StepKind, StepRole
from clew.playback.host import AnimationHandle, Checkpoint, HostPlugin, SettlingHost
from clew.plugins import DriverError
from clew.telemetry import span
from clew.tracking import (
    EventKind,
    PlanStatus,
    PlanTracker,
    QuestionKind,
    StepProgress,
    TrackerEvent,
    TrackerState,
    TrackingConfig,
)
from clew.visibility import Feature, visible_to

__all__ = [
    "AutoplayCommand",
    "CueData",
    "Player",
    "PlayerState",
    "Status",
    "StepData",
    "StepStatus",
]

_AUTOPLAY_INTERVAL = 2.0
"""Seconds between autoplay steps at speed 1.0."""


_QUIET = frozenset({EventKind.RAN, EventKind.SKIPPED, EventKind.GAP_FILLED, EventKind.DONE})

StepStatus = Literal["pending", "animating", "done", "skipped", "adapted", "error"]


class Status(enum.StrEnum):
    """What the player is doing."""
    IDLE = "idle"
    READY = "ready"
    PLAYING = "playing"
    ANIMATING = "animating"
    WAITING = "waiting"
    ASKING = "asking"
    DONE = "done"
    ERROR = "error"


class AutoplayCommand(TypedDict):
    """The command that turns autoplay on or off."""
    op: Literal["autoplay"]
    on: bool
    speed: NotRequired[float]


class CueData(TypedDict):
    """A target and its tip, for a blue or orange box."""
    target: str
    tip: str


class StepData(TypedDict):
    """One step in the player's state."""
    id: str
    title: str
    status: StepStatus
    action: CueData | None
    explanation: CueData | None


class PlayerState(TypedDict):
    """The player's state as sent to a UI."""
    scenarios: list[str]
    scenario: str | None
    steps: list[StepData]
    index: int
    status: str
    autoplay: bool
    speed: float
    question: str | None
    message: str | None


class _Dry:
    """Driver proxy: records the step instead of executing it, and reports its effect as if done.

    Used when an animator exists so the effect can be applied after the animation. The
    tracker verifies *results in* against this virtual observation.
    """

    def __init__(self, host: HostPlugin) -> None:
        self.host = host
        self.dry = False
        self.pending: Step | None = None

    def execute(self, step: Step) -> None:
        if not self.dry:
            with span("clew.driver.execute", clew_step_id=step.id):
                self.host.driver.execute(step)

            return

        self.pending = step

    def observe(self) -> ObservedState:
        with span("clew.driver.observe"):
            real = self.host.driver.observe()

        step = self.pending

        if step is None:
            return real

        screen = Screen(real.visible, real.collapsed).apply(step.changes)

        return ObservedState(
            screen.visible,
            screen.collapsed,
            real.pins,
            real.selection,
            real.facts | frozenset[Fact](step.results_in),
        )


@dataclass
class _Checkpoint:
    token: Checkpoint
    tracker: TrackerState


@dataclass
class _Animation:
    handle: AnimationHandle
    step: Step
    before: TrackerState
    index: int
    message: str | None = None


class Player:
    """Play scenarios step by step through a host plugin."""

    def __init__(self, host: HostPlugin, config: TrackingConfig | None = None) -> None:
        """Read the host's scenarios. ``config`` tunes plan tracking."""
        self.host = host
        self._config = config
        self._proxy = _Dry(host)
        self._scenarios: dict[str, Scenario] = {}
        self._picker_names: list[str] = []
        self._name: str | None = None
        self._tracker: PlanTracker | None = None
        self._tstate: TrackerState | None = None
        self._status = Status.IDLE
        self._checkpoints: dict[int, _Checkpoint] = {}
        self._setup_done = False
        self._animation: _Animation | None = None
        self._autoplay = False
        self._speed = 1.0
        self._clock = 0.0
        self._message: str | None = None
        self._listeners: list[Callable[[], None]] = []
        self._notifying = False
        self.refresh()

    # ------------------------------------------------------------------ observers

    def subscribe(self, callback: Callable[[], None]) -> None:
        """Call ``callback()`` whenever the state may have changed."""
        self._listeners.append(callback)

    def _changed(self) -> None:
        if self._notifying:
            return

        self._notifying = True

        try:
            for listener in list(self._listeners):
                listener()
        finally:
            self._notifying = False

    # ------------------------------------------------------------------ commands

    def refresh(self) -> None:
        """Reload the scenarios from the host."""
        self._scenarios = dict(self.host.scenarios())
        self._picker_names = sorted(visible_to(self._scenarios, Feature.PICKER))

    def command(self, cmd: Mapping[str, object]) -> PlayerState:
        """Run one schema command and return the new state. Never raises on bad input."""
        op = cmd.get("op")
        self._message = None

        try:
            match op:
                case "list":
                    self.refresh()
                case "load":
                    self.load(str(cmd["name"]))
                case "start":
                    self.start()
                case "next":
                    self.next()
                case "previous":
                    self.previous()
                case "jump":
                    self.jump(_int(cmd["index"]))
                case "autoplay":
                    speed = cmd.get("speed")
                    self.autoplay(bool(cmd["on"]), _float(speed) if speed is not None else None)
                case "answer":
                    self.answer(bool(cmd["yes"]))
                case "stop":
                    self.stop()
                case _:
                    self._message = f"unknown op: {op!r}"
        except (KeyError, ValueError, TypeError, DriverError) as error:
            self._message = f"{op}: {error}"

        self._changed()

        return self.state()

    def load(self, name: str) -> None:
        """Load the scenario ``name`` as the current plan. Raises ``ValueError`` if unknown."""
        if name not in self._scenarios:
            self.refresh()

        if name not in self._scenarios:
            raise ValueError(f"unknown scenario {name!r}")

        self._discard_animation()
        scenario = self._scenarios[name]
        values = resolve_bindings(scenario, self.host.bindings(scenario))
        plan = Plan(
            (name,),
            tuple(
                PlannedStep(
                    StepKind.GUIDED,
                    StepRole.CONTEXT,
                    step.id,
                    (),
                    scenario=name,
                    step=step,
                    facts=step.results_in,
                )
                for step in scenario.steps
            ),
            1.0,
        )
        self._tracker = PlanTracker(self._proxy, self._config, {name: scenario})
        self._tstate = self._tracker.start(plan, values)
        self._name = name
        self._checkpoints.clear()
        self._setup_done = False
        self._status = Status.READY

    def start(self) -> None:
        """Set up the host if needed and run the next step. A finished scenario restarts."""
        scenario = self._require_scenario()

        if self._status is Status.DONE and self._name is not None:
            if 0 in self._checkpoints:
                # Restart: put the host back exactly as it was before step 1 (selection, layout,
                # data). Only reloading the plan would leave the finished state in place, so every
                # step would be skipped as already done and nothing would visibly happen.
                self._rewind(0)
            else:
                self.load(self._name)  # the library key, which may differ from ``scenario.name``

        if not self._setup_done:
            self.host.setup(scenario)
            self._setup_done = True

        self.next()

    def next(self) -> None:
        """Complete the running animation, then run one more step (observing first)."""
        state = self._require_state()

        if self._status is Status.ASKING:
            self._message = "answer the question first"

            return

        if self._animation is not None:
            self._finish_animation(complete=True)

            if self._status is Status.ERROR:
                return

        if not self._setup_done:
            self.host.setup(self._require_scenario())
            self._setup_done = True

        if state.status is PlanStatus.DONE:
            self._status = Status.DONE

            return

        if state.status is PlanStatus.PAUSED:
            self._step(lambda tracker, s: tracker.resume(s))
        else:
            self._step(lambda tracker, s: tracker.tick(s))

    def previous(self) -> None:
        """Jump back one step."""
        self.jump(max(self._position() - 1, 0))

    def jump(self, index: int) -> None:
        """Go to ``index`` steps completed. Forward runs each step in order; backward restores."""
        state = self._require_state()
        index = max(0, min(index, len(state.steps)))
        position = self._position()

        if index < position or (self._animation is not None and index <= position):
            self._rewind(index)

            return

        if self._animation is not None:
            self._finish_animation(complete=True)

        self._step_forward_to(index)

    def _step_forward_to(self, index: int) -> None:
        """Run steps until ``index`` are completed, or until only the user can move on."""
        stalls = 0

        while self._position() < index and self._status in (
            Status.READY,
            Status.PLAYING,
            Status.ANIMATING,
            Status.WAITING,
            Status.ASKING,
        ):
            before = self._position()

            if self._status is Status.ASKING:
                question = self._require_state().question

                if question is None or question.kind is not QuestionKind.RESUME_OFFER:
                    break  # other questions (pins, extra changes) are the user's to answer

                self.answer(True)  # the click already said "go on"
                stalls += 1

                if stalls > 3:
                    break

                continue

            if self._status is Status.WAITING:
                # A click means "show me that step now": let the host finish what it's waiting for.
                if not isinstance(self.host, SettlingHost):
                    break

                self.host.settle()

            self.next()

            if self._position() > before:
                stalls = 0
            else:
                stalls += 1  # e.g. a wait just ended; allow a couple of rounds to move on

                if stalls > 2:
                    break

    def autoplay(self, on: bool, speed: float | None = None) -> None:
        """Turn autoplay on or off, optionally changing its speed, which must be positive."""
        if speed is not None:  # colint: ignore[API-006] - zero differs from None
            if speed <= 0:
                raise ValueError("speed must be positive")

            self._speed = speed

        self._autoplay = on
        self._clock = 0.0

    def answer(self, yes: bool) -> None:
        """Answer the open question. Raises ``ValueError`` if there is none."""
        if self._status is not Status.ASKING:
            raise ValueError("no open question")

        self._step(lambda t, s: t.answer(s, yes))

    def stop(self) -> None:
        """Discard the animation and reload the current scenario if one is selected."""
        self._discard_animation()

        if self._name is not None:
            self.load(self._name)
        else:
            self._status = Status.IDLE

    def tick(self, dt: float) -> None:
        """Advance time by ``dt`` seconds: polls animation progress and drives autoplay."""
        animation = self._animation

        if animation is not None:
            if animation.handle.progress >= 1.0:
                self.animation_finished()

            return

        if not self._autoplay or self._status not in (Status.READY, Status.PLAYING, Status.WAITING):
            return

        self._clock += dt

        if self._clock >= _AUTOPLAY_INTERVAL / self._speed:
            self._clock = 0.0

            if self._status is Status.READY and not self._setup_done:
                self.start()
            else:
                self.next()

            self._changed()

    def animation_finished(self) -> None:
        """The host finished animating by itself: apply the action once and settle."""
        # The host may report completion after a tick already settled the animation.
        if self._animation is not None:  # colint: ignore[API-001]
            self._finish_animation(complete=True)
            self._changed()

    # ------------------------------------------------------------------ state

    def state(self) -> PlayerState:
        """Return the current state for a UI."""
        ts = self._tstate
        steps: list[StepData] = []
        index = 0
        question: str | None = None

        if ts is not None:
            index = self._position()
            failing = ts.current if ts.status is PlanStatus.ERROR else None

            for i, tracked in enumerate(ts.steps):
                planned = tracked.planned
                step = planned.step
                title = (
                    (step.action or step.look or step.id) if step is not None else planned.intent
                )
                steps.append(
                    {
                        "id": planned.step_id or planned.ref,
                        "title": title,
                        "status": self._step_status(i, tracked.progress, failing),
                        "action": _cue(step.action_target, step.action_tip, step.action)
                        if step is not None
                        else None,
                        "explanation": _cue(
                            step.explanation_target, step.explanation_tip, step.look
                        )
                        if step is not None
                        else None,
                    }
                )

            question = ts.question.text if ts.question is not None else None

        return {
            "scenarios": self._picker_names.copy(),
            "scenario": self._name,
            "steps": steps,
            "index": index,
            "status": self._status.value,
            "autoplay": self._autoplay,
            "speed": self._speed,
            "question": question,
            "message": self._message,
        }

    def _step_status(self, i: int, progress: StepProgress, failing: int | None) -> StepStatus:
        animation = self._animation

        if animation is not None and i == animation.index:
            return "animating"

        if animation is not None and i > animation.index:
            return "pending"

        if i == failing:
            return "error"

        match progress:
            case StepProgress.PENDING:
                return "pending"
            case StepProgress.SKIPPED | StepProgress.VERIFIED:
                return "skipped"
            case StepProgress.ADAPTED:
                return "adapted"
            case _:
                return "done"

    # ------------------------------------------------------------------ internals

    def _require_state(self) -> TrackerState:
        if self._tstate is None:
            raise ValueError("no scenario loaded")

        return self._tstate

    def _require_tracker(self) -> PlanTracker:
        if self._tracker is None:
            raise ValueError("no scenario loaded")

        return self._tracker

    def _require_scenario(self) -> Scenario:
        if self._name is None:
            raise ValueError("no scenario loaded")

        return self._scenarios[self._name]

    def _position(self) -> int:
        """Steps completed. While animating, the animated step does not count yet."""
        if self._animation is not None:
            return self._animation.index

        state = self._require_state()
        current = state.current

        return len(state.steps) if current is None else current

    @staticmethod
    def _copy(state: TrackerState) -> TrackerState:
        return TrackerState.from_dict(state.to_dict())

    def _step(self, action: Callable[[PlanTracker, TrackerState], list[TrackerEvent]]) -> None:
        tracker, state = self._require_tracker(), self._require_state()
        position = self._position()
        before = self._copy(state)

        if position not in self._checkpoints:
            self._checkpoints[position] = _Checkpoint(self.host.capture(), self._copy(state))

        animator = self.host.animator
        self._proxy.dry = animator is not None
        self._proxy.pending = None

        try:
            events = action(tracker, state)

            if state.current is None and state.status is PlanStatus.ACTIVE:
                events += tracker.tick(state)
        finally:
            self._proxy.dry = False

        pending, self._proxy.pending = self._proxy.pending, None

        if pending is not None and animator is not None:
            handle = animator.begin(pending)

            if handle is not None:
                note = events[-1].message if events else None
                self._animation = _Animation(handle, pending, before, position, note)
                self._status = Status.ANIMATING
                self._message = note

                return

            if not self._execute_for_real(pending, before):
                return

        self._settle(events)

    def _execute_for_real(self, step: Step, before: TrackerState) -> bool:
        try:
            with span("clew.driver.execute", clew_step_id=step.id):
                self.host.driver.execute(step)
        except DriverError as error:
            self._tstate = before
            self._status = Status.ERROR
            self._message = f"{step.id} failed: {error}"

            return False

        return True

    def _settle(self, events: list[TrackerEvent]) -> None:
        state = self._require_state()
        # Routine progress (ran, skipped, done) isn't worth a message bar: the step list and the
        # button already show it. Only surface what the user may need to act on or understand.
        last = events[-1] if events else None
        self._message = last.message if last is not None and last.kind not in _QUIET else None

        match state.status:
            case PlanStatus.DONE:
                self._status = Status.DONE
            case PlanStatus.ASKING | PlanStatus.OFFERED:
                self._status = Status.ASKING
            case PlanStatus.WAITING | PlanStatus.NEEDS_GAP:
                self._status = Status.WAITING
            case PlanStatus.ERROR:
                self._status = Status.ERROR
            case _:
                self._status = Status.PLAYING

    def _finish_animation(self, *, complete: bool) -> None:
        animation, self._animation = self._animation, None

        if animation is None:
            return

        animator = self.host.animator

        if complete and (blocked := self._pin_conflicts(animation.step)):
            complete = False  # a pin was set while it animated: honour it, apply nothing
            self._message = f"{animation.step.id} is blocked by a pin: " + "; ".join(blocked)

            if animator is not None:
                animator.cancel(animation.handle)

            self._tstate = animation.before
            self._status = Status.PLAYING if self._position() else Status.READY

            return

        if animator is not None:
            if complete:
                animator.complete(animation.handle)
            else:
                animator.cancel(animation.handle)

        if not complete:
            self._tstate = animation.before

            return

        if self._execute_for_real(animation.step, animation.before):
            self._settle([])
            self._message = animation.message

    def _pin_conflicts(self, step: Step) -> list[str]:
        if self._tracker is None:
            return []

        try:
            with span("clew.driver.observe"):
                observed = self.host.driver.observe()

            return self._tracker.pin_conflicts(step, observed)
        except DriverError:
            return []  # the execute below reports a broken host

    def _discard_animation(self) -> None:
        self._finish_animation(complete=False)

    def _rewind(self, index: int) -> None:
        self._discard_animation()
        key = max((k for k in self._checkpoints if k <= index), default=None)

        if key is None:
            raise ValueError("no checkpoint to go back to")

        checkpoint = self._checkpoints[key]
        self.host.restore(checkpoint.token)
        self._tstate = self._copy(checkpoint.tracker)

        for later in [k for k in self._checkpoints if k > key]:
            del self._checkpoints[later]

        self._status = Status.READY if key == 0 else Status.PLAYING
        self._message = None


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise TypeError(f"expected a number, got {value!r}")

    return int(value)


def _float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise TypeError(f"expected a number, got {value!r}")

    return float(value)


def _cue(target: object, tip: str | None, fallback: str | None) -> CueData | None:
    """One action or explanation cue for the state schema, or None without a target."""
    if target is None:
        return None

    return {"target": str(target), "tip": tip or fallback or ""}
