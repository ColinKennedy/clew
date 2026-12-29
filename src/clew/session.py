"""Run a hybrid plan across host interactions using the host's plugins."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import wraps
from typing import Concatenate, Generic, Literal, ParamSpec, Protocol, TypeVar, runtime_checkable
from uuid import uuid4

from clew.binding import slots_of
from clew.config import Matching
from clew.handoff import SessionLock, outside
from clew.model import Fact, ObservedState, Step
from clew.persistence import Claimed, Conversation, HostState, PlanStore
from clew.phrases import is_withdrawal, selected_ids
from clew.planning import Plan, PlannedStep, Planner, RevisionNeedsGuidance
from clew.plugins import (
    DriverError,
    GapFiller,
    GapFillResult,
    SlotFillRequest,
    SlotFillResult,
    SlotGapFiller,
    TurnClassifier,
    ViewProvider,
)
from clew.ranking import Library, missing_facts, observed_facts
from clew.session_layouts import SessionLayouts
from clew.step_layouts import StepLayoutStore
from clew.telemetry import annotate, span, state_change, traced
from clew.tracking import (
    EventKind,
    GapRequest,
    PlanStatus,
    PlanTracker,
    Question,
    QuestionKind,
    StepProgress,
    TrackedStep,
    TrackerEvent,
    TrackerState,
    failed_attempt,
)

_P = ParamSpec("_P")
_R = TypeVar("_R")
_Key = TypeVar("_Key", int, tuple[int, int])
PreviousStepAction = Literal["restore", "view"]


@runtime_checkable
class _Chooser(Protocol):
    """Optional GapFiller hook. Suggest IDs only. The curated steps do the selecting."""

    def choose(
        self, slot: str, intent: str, state: ObservedState
    ) -> Mapping[str, str] | None: ...


class Turn(StrEnum):
    """What a chat message sent during a plan means for the plan."""

    CONTINUE = "continue"
    PAUSE = "pause"  # noqa: DC06 - used by the host
    RESUME = "resume"
    REVISE = "revise"
    NEW = "new"
    ABANDON = "abandon"


@dataclass(frozen=True)
class Proposal:
    """A plan the user can review before it runs. Nothing has been executed yet."""

    plan: Plan
    bindings: Mapping[str, str]
    """Values for the data slots, whether typed by the user or defaulted from an example."""
    defaults: frozenset[str]
    """Slots whose value is only an example default; a real value should replace them."""
    unbound: Mapping[str, int]
    """Slots with no value at all, each with the index of the first step that needs it."""
    revision: int = 0
    """0 for the first plan, +1 for each retry."""
    done: frozenset[int] = frozenset()
    """Indexes of completed steps retained from an earlier run of this plan."""
    progress: Mapping[int, StepProgress] = field(default_factory=dict)
    """Execution outcomes of retained steps, indexed by their position in this proposal."""


@dataclass(frozen=True)
class RevisionFeedback:
    """Rejected indexes belong to the old plan. A reason means it is still current."""

    rejected: tuple[int, ...]
    reason: str | None = None


class _Views(Generic[_Key]):
    """Opaque handles owned by a session."""

    def __init__(self, provider: ViewProvider, name: str = "view") -> None:
        self.provider = provider
        self.name = name
        self.handles: dict[_Key, str] = {}

    def capture(self, key: _Key) -> None:
        try:
            with outside("clew.plugin.capture_view", clew_step_key=key, clew_view_kind=self.name):
                self.handles[key] = self.provider.capture_view()
                state_change(f"{self.name}[{key}]", "absent", "saved")
        except Exception:
            # The plugin span records the failure. A completed action stays completed.
            return

    def drop(self, key: _Key) -> None:
        if key not in self.handles:
            return

        handle = self.handles.pop(key)
        state_change(f"{self.name}[{key}]", "saved", "released")

        try:
            with outside("clew.plugin.release_view", clew_step_key=key):
                self.provider.release_view(handle)
        except Exception:
            # Keep releasing the rest if the host has already gone away.
            return

    def remap(self, keys: Mapping[_Key, _Key]) -> None:
        for old in list(self.handles):
            if old not in keys:
                self.drop(old)

        self.handles = {keys[k]: handle for k, handle in self.handles.items()}

    def restore(self, key: _Key) -> None:
        try:
            with outside("clew.plugin.restore_view", clew_step_key=key, clew_view_kind=self.name):
                self.provider.restore_view(self.handles[key])
        except ValueError:
            raise
        except Exception as error:
            raise ValueError("The host could not restore this view.") from error


class SessionViews:
    """The screens a session can return to, as ``session.views``.

    A *run* view is saved when a step completes (0 is the starting view). A *preview* is the
    first look at a step through ``show``. Step numbers start at 1. Restoring never changes
    progress.
    """

    def __init__(
        self, session: Session, provider: ViewProvider | None,
        preview: Callable[[Step], None] | None,
    ) -> None:
        """Keep view snapshots only when the host supplies a ``provider``."""
        self._session = session
        self._runs = _Views[int](provider) if provider is not None else None
        self._previews = (
            _Views[tuple[int, int]](provider, "preview_view")
            if provider is not None and preview is not None else None
        )
        # Keep the identity of a saved step alive until its snapshot is released.
        self._preview_refs: dict[tuple[int, int], PlannedStep] = {}
        self._preview = preview

    @property
    def supported(self) -> bool:
        """The host can save and restore views."""
        return self._runs is not None

    @property
    def previews_supported(self) -> bool:
        """The host can ``show`` a step."""
        return self._preview is not None

    @property
    def saved(self) -> list[int]:
        """Step numbers ``restore`` accepts. Zero refers to the starting view."""
        session = self._session

        with session.lock.reading():
            if self._runs is None or session.state is None or session.proposal is not None:
                return []

            keys = self._runs.handles

            return ([0] if -1 in keys else []) + [
                i for i, step in enumerate(session.state.steps, 1) if step.key in keys
            ]

    @property
    def previewed(self) -> list[int]:
        """Step numbers with a saved first preview in the displayed plan."""
        with self._session.lock.reading():
            if self._previews is None:
                return []

            return [
                i for i, key in enumerate(preview_keys(self._steps()), 1)
                if key in self._previews.handles
            ]

    @traced("clew.session.restore_view")
    def restore(self, number: int) -> None:
        """Restore the view after a numbered step (0 for start), leaving progress intact."""
        session = self._session

        with session.lock:
            annotate(clew_step=number)

            if self._runs is None or session.state is None or number not in self.saved:
                raise ValueError("No saved view is available for this step.")

            with session._own_changes():
                self._runs.restore(session.state.steps[number - 1].key if number else -1)

            state_change("session.view", "current", number)
            session.checkpoint("restore_view")

    @traced("clew.session.view_step")
    def show(self, number: int) -> None:
        """Show the numbered step from the live screen and remember its first successful preview."""
        session = self._session

        with session.lock:
            annotate(clew_step=number)
            steps = self._steps()

            if self._preview is None:
                raise ValueError("This host does not provide step previews.")

            if not 1 <= number <= len(steps):
                raise ValueError("No step exists with that number.")

            state, tracker = session.state, session.tracker
            values: Mapping[str, str] = state.bindings if state else {}

            if session.proposal:
                values = session.proposal.bindings

            planned = steps[number - 1]
            preview = tracker._preview(
                planned, values, session._observe(), session.layouts.at(steps, number - 1)
            )

            with session._own_changes(), outside("clew.plugin.preview_step", clew_step=number):
                self._preview(preview)

                if (
                    session.proposal is None and state is not None
                    and state.steps[number - 1].progress in (
                        StepProgress.RAN, StepProgress.ADAPTED, StepProgress.VERIFIED,
                    )
                ):
                    selection = tracker._preview_selection(planned, values, session._observe())

                    if selection is not None:
                        with outside(
                            "clew.driver.execute",
                            clew_step_id=selection.id, clew_step_index=number - 1,
                        ):
                            tracker.driver.execute(selection)

                        if missing_facts(selection.results_in, observed_facts(session._observe())):
                            raise ValueError("The host could not show this step's selected result.")

            if self._previews is not None:
                key = preview_keys(steps)[number - 1]

                if key not in self._previews.handles:
                    self._previews.capture(key)

                    if key in self._previews.handles:
                        self._preview_refs[key] = planned

            session.checkpoint("preview")

    @traced("clew.session.restore_step_view")
    def restore_preview(self, number: int) -> None:
        """Return to the first successful preview of the numbered step."""
        with self._session.lock:
            annotate(clew_step=number)

            if self._previews is None or number not in self.previewed:
                raise ValueError("View this step before restoring its view.")

            with self._session._own_changes():
                self._previews.restore(preview_keys(self._steps())[number - 1])

            self._session.checkpoint("restore_preview")
            state_change("session.preview_view", "current", number)

    @traced("clew.session.clear_views")
    def clear(self) -> None:
        """Release any remaining host snapshots at session shutdown."""
        with self._session.lock:
            if self._runs:
                self._runs.remap({})

            self._clear_previews()

    def _steps(self, *, running: bool = False) -> tuple[PlannedStep, ...]:
        session = self._session

        if session.proposal is not None and not running:
            return session.proposal.plan.steps

        return tuple(step.planned for step in session.state.steps) if session.state else ()

    def _save_progress(self, step: TrackedStep) -> None:
        if self._runs is None:
            raise RuntimeError("Saving progress needs a run store.")

        self._runs.drop(step.key)

        if step.progress is not StepProgress.PENDING:
            self._runs.capture(step.key)

    def _begin(self, keep_previews: bool) -> None:
        """A plan starts: forget the last plan's views and save the starting one."""
        if keep_previews:
            self._prune()
        else:
            self._clear_previews()

        if self._runs:
            self._runs.remap({})
            self._runs.capture(-1)

    def _keep_runs(self, keys: Mapping[int, int]) -> None:
        """A revised plan resumes: follow its kept steps (old key to new) and the start."""
        if self._runs:
            self._runs.remap({-1: -1, **keys})

    def _prune(self) -> None:
        if self._previews is not None:
            keys = set(preview_keys(self._steps()))
            keys.update(preview_keys(self._steps(running=True)))
            self._previews.remap({key: key for key in keys})
            self._preview_refs = {
                key: step for key, step in self._preview_refs.items() if key in keys
            }

    def _clear_previews(self) -> None:
        if self._previews:
            self._previews.remap({})
            self._preview_refs.clear()


def _serialized(
    method: Callable[Concatenate[Session, _P], _R],
) -> Callable[Concatenate[Session, _P], _R]:
    """Keep an MCP restore from racing an advance on a different worker."""

    @wraps(method)
    def run(session: Session, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with session.lock:
            if session._journal:
                session._journal.check()

            try:
                result = method(session, *args, **kwargs)
            except RevisionNeedsGuidance:
                session.checkpoint("revision_refused")

                raise
            except BaseException:
                # A shutdown checkpoint must never erase an unresolved dispatch.
                if session._journal and session._journal.uncertain:
                    session._journal.blocked = True

                raise

            session.checkpoint(method.__name__)

            return result

    return run


# Stays here because it needs _serialized at import.
class Session:  # colint: ignore[STY-004]
    """Own one active plan and coordinate its guided steps and gap fills.

    With `use_example_defaults`, the first scenario that uses an unresolved slot may
    supply its first example value. Host-provided values always take precedence.
    """

    def __init__(
        self,
        planner: Planner,
        tracker: PlanTracker,
        filler: GapFiller,
        *,
        use_example_defaults: bool = False,
        default_matching: Matching = "classic",
        classifier: TurnClassifier | None = None,
        views: ViewProvider | None = None,
        preview: Callable[[Step], None] | None = None,
        explain: Callable[[bool], None] | None = None,
        layouts: StepLayoutStore | None = None,
        store: PlanStore | None = None,
        conversation: Conversation | None = None,
        host_state: HostState | None = None,
    ) -> None:
        """Set up a session with no plan. The class docstring describes the options."""
        # NOTE: `clew._archive` imports this module, so a top-level import would be circular.
        from clew._archive import Journal

        # Kept explicit: a host store may define __len__ and be empty
        if (
            (store is None) != (conversation is None) or (host_state and store is None)  # colint: ignore[API-006]  # noqa: E501
        ):
            raise ValueError("Supply both store and conversation to enable persistence.")

        self._journal: Journal | None = None
        self._settings: dict[str, int | bool] = {}

        if default_matching != "classic":
            planner.check_matching(default_matching)

        self._default_matching = default_matching
        self.planner = planner
        self.lock = SessionLock()
        self.views = SessionViews(self, views, preview)
        self.layouts = SessionLayouts(self, layouts)
        self.layouts.refresh()
        self._explain = explain
        self._explanation_mode = False
        self._previous_step_action: PreviousStepAction = "restore"
        self.tracker = self._attach(
            tracker,
            tracker.lib,
            filler.resolve_slots if isinstance(filler, SlotGapFiller) else tracker.resolve_slots,
        )
        self.filler = filler
        self._use_example_defaults = use_example_defaults
        self.classifier = classifier
        self.state: TrackerState | None = None
        self._fill_detail = ""
        self._pending_gap: GapRequest | None = None
        self.proposal: Proposal | None = None
        self.revision_feedback: RevisionFeedback | None = None
        self._typed: dict[str, str] = {}
        self._plan: Plan | None = None  # the plan that is running now
        self._resume: TrackerState | None = None  # a running plan that is being revised
        self._carry: dict[int, tuple[StepProgress, int]] = {}  # index -> progress and old key
        self.operation_id: str | None = None
        self.next_plan_id: str | None = None
        self._denied: dict[int, tuple[Plan, TrackerState]] = {}
        self._next_denial = 1
        self._reapproved: tuple[int, TrackerState] | None = None

        # Kept explicit: a host store may define __len__ and be empty
        if store is not None and conversation is not None:  # colint: ignore[API-006]
            journal = Journal(store, conversation, host_state)
            journal.reopen(self)
            self._journal = journal
            self.tracker._reserve = self._reserve
            self.tracker._receipt = self._receipt

    def checkpoint(self, operation: str = "host") -> None:
        """Save host changes between commands. Session mutations save automatically."""
        # Hosts use the same checkpoint hook for durable and in-memory sessions.
        if self._journal:  # colint: ignore[API-001]
            with self.lock:
                self._journal.save(self, operation)

    # wanna-split: ignore[WS201] # the claim digest is three lines of this reservation
    def _reserve(self, state: TrackerState, i: int, step: Step, inputs: dict[str, str]) -> bool:
        """Commit the uncertain state before calling a driver, including on auto-run."""
        if not self._journal:
            raise RuntimeError("Reserving an attempt needs a journal.")

        pending = TrackerState.from_dict(state.to_dict())
        failed_attempt(pending, i, step, inputs, operation="execute")
        pending.approved = None
        tracked = state.steps[i]
        attempt: dict[str, object] = {
            "attempt_id": step.attempt_id, "step_id": tracked.planned.occurrence_id,
            "target": str(step.action_target) if step.action_target else None, "inputs": inputs,
        }

        if not step.repeatable:
            prior = state.attempts.get(tracked.key)
            identity = [tracked.planned.occurrence_id, inputs, prior["id"] if prior else None]
            canonical = json.dumps(identity, sort_keys=True).encode()
            attempt["claim"] = hashlib.sha256(canonical).hexdigest()

        try:
            self._journal.save(self, "dispatch", pending=pending, attempt=attempt)
        except Claimed as conflict:
            self._journal.events.pop()
            self._journal.blocked = False
            failed_attempt(state, i, replace(step, attempt_id=conflict.attempt_id),
                           inputs, operation="execute")
            state.approved = None
            self._journal.save(self, "shared_attempt", attempt={"attempt_id": conflict.attempt_id})

            return False

        return True

    def _receipt(self, state: TrackerState, i: int, step: Step, outputs: dict[str, str]) -> None:
        if not self._journal:
            raise RuntimeError("Saving a receipt needs a journal.")

        self._journal.save(self, "verified", attempt={
            "attempt_id": step.attempt_id, "step_id": state.steps[i].planned.occurrence_id,
            "progress": state.steps[i].progress.value, "outputs": outputs,
        })

    def _attach(
        self,
        tracker: PlanTracker,
        library: Library | None,
        resolve_slots: Callable[[SlotFillRequest], SlotFillResult] | None,
    ) -> PlanTracker:
        """A tracker like ``tracker`` that reports to this session."""
        attached = PlanTracker(
            tracker.driver, tracker.config, library, self._fill,
            stepwise=tracker.stepwise, resolve_slots=resolve_slots,
        )

        if self._journal:
            attached._reserve = self._reserve
            attached._receipt = self._receipt

        attached._choice_hook = self._choose

        if self.views.supported:
            attached._on_progress = self.views._save_progress

        return attached

    @property
    def default_matching(self) -> Matching:
        """The matching mode used when a call does not name one."""
        return self._default_matching

    @traced("clew.session.configure_matching")
    @_serialized
    def configure_matching(self, default_matching: Matching) -> None:
        """Set the default for future calls in this session, leaving existing plans intact."""
        self.planner.check_matching(default_matching)
        state_change("session.default_matching", self._default_matching, default_matching)
        self._default_matching = default_matching

    @property
    def previous_step_action(self) -> PreviousStepAction:
        """What Previous does: restore a saved view or adapt the step to the screen."""
        return self._previous_step_action

    @traced("clew.session.configure_navigation")
    @_serialized
    def configure_navigation(self, previous_step_action: PreviousStepAction) -> None:
        """Choose whether Previous restores a saved view or adapts to the live screen."""
        if previous_step_action not in ("restore", "view"):
            raise ValueError("previous_step_action must be 'restore' or 'view'.")

        state_change(
            "session.previous_step_action", self._previous_step_action, previous_step_action,
        )
        self._previous_step_action = previous_step_action

    @property
    def explanation_mode(self) -> bool | None:
        """The explanation mode, or None if the host has no ``explain`` hook."""
        return self._explanation_mode if self._explain is not None else None

    @traced("clew.session.set_explanation_mode")
    @_serialized
    def set_explanation_mode(self, enabled: bool) -> None:
        """Show or hide host guidance without changing execution or the plan."""
        if self._explain is None:
            raise ValueError("This host does not provide on-screen explanations.")

        with outside("clew.plugin.explain", clew_enabled=enabled):
            self._explain(enabled)

        state_change("session.explanation_mode", self._explanation_mode, enabled)
        self._explanation_mode = enabled

    @property
    def idle(self) -> bool:
        """True when no plan is running, so the planner can be swapped."""
        return self.state is None or self.state.status is PlanStatus.DONE

    @property
    def request(self) -> str:
        """The user's request behind the proposal or running plan, or an empty string."""
        if self.proposal:
            return self.proposal.plan.request

        return self._plan.request if self.state and self._plan else ""

    def _observe(self) -> ObservedState:
        with outside("clew.driver.observe"):
            return self.tracker.driver.observe()

    def _look_at_layout(self, *, automated: bool) -> None:
        """Record the boundary between user edits and unrelated panel changes."""
        state = self.state

        if state is None or not self.layouts.supported:
            return

        try:
            self.tracker.look(state, self._observe(), automated=automated)
        except DriverError as error:
            annotate(clew_layout_error=str(error))

    @contextmanager
    def _own_changes(self) -> Iterator[None]:
        """Exclude ClewKit's changes from suggested step layouts."""
        self._look_at_layout(automated=False)

        try:
            yield
        finally:
            self._look_at_layout(automated=True)

    @traced("clew.session.classify")
    @_serialized
    def classify(self, message: str) -> Turn:
        """Classify a plan message. Fall back to pause when its intent is unclear."""
        if is_withdrawal(message):
            return Turn.ABANDON

        if self.classifier is None:
            return Turn.PAUSE

        plan = " → ".join(self.state.intents) if self.state is not None else ""

        try:
            with outside("clew.plugin.turn_classifier"):
                kind = self.classifier.classify(message, plan)
        except Exception:  # a failing plugin must not break the chat
            return Turn.PAUSE

        label = kind if isinstance(kind, Turn) else Turn.PAUSE
        annotate(clew_turn_kind=label.value)

        return label

    @_serialized
    def use_planner(self, planner: Planner) -> None:
        """Switch to a new planner (e.g. after the user saved a scenario). Only when ``idle``."""
        if not self.idle:
            raise RuntimeError("a plan is running; swap the planner when it is done")

        with span("clew.session.use_planner"):
            if self._default_matching != "classic":
                planner.check_matching(self._default_matching)

            state_change("session.planner", id(self.planner), id(planner))
            self.planner = planner
            self.layouts.refresh()
            self.tracker = self._attach(self.tracker, planner.lib, self.tracker.resolve_slots)

    # ------------------------------------------------------------------ review before running

    @traced("clew.session.propose")
    @_serialized
    def propose(
        self, request: str, bindings: Mapping[str, object] | None = None, *,
        ui_preferences: Sequence[str] | None = None,
        matching: Matching | None = None,
    ) -> Proposal:
        """Plan ``request`` without running it, so the user can review the steps first.

        Follow with ``approve``, or with ``revise`` if some steps are bad. ``bindings`` are
        values the host already knows (the selected shot, a name found in the request).
        ``ui_preferences`` lists the host's surface names, favorite first.
        """
        annotate(clew_request=request)
        plan = self.planner.plan_request(
            request, self._observe(), ui_preferences=ui_preferences,
            matching=self.default_matching if matching is None else matching,
        )

        return self._new_proposal(plan, bindings)

    def _new_proposal(self, plan: Plan, bindings: Mapping[str, object] | None) -> Proposal:
        if plan.cancelled:
            self.discard()

            return Proposal(plan, {}, frozenset(), {})

        self._typed = {k: str(v) for k, v in (bindings or {}).items()}

        if any(s.pending for s in plan.steps):
            # Selections passed by the chat are context, not an answer.
            self._typed = {}

        self._resume, self._carry = None, {}
        plan = _identified(plan)

        if self.next_plan_id:
            plan = replace(plan, plan_id=self.next_plan_id)
            self.next_plan_id = None

        proposal = self._propose(plan, 0)
        self._review_feedback(None)

        return proposal

    def _review_feedback(self, feedback: RevisionFeedback | None) -> None:
        """Keep feedback with this request, including when the host binds a slot."""
        state_change("session.revision_feedback", self.revision_feedback, feedback)
        self.revision_feedback = feedback

    @traced("clew.session.revise")
    @_serialized
    def revise(
        self,
        rejected: Sequence[int],
        note: str = "",
        *,
        revised_intents: Sequence[str] | None = None,
        require_guidance: bool = False,
        ui_preferences: Sequence[str] | None = None,
        matching: Matching | None = None,
        denied_plan: int | None = None,
    ) -> Proposal:
        """Plan again after the user marked steps bad (0-based indexes into ``plan.steps``).

        Works on a proposal, a running plan, or a completed plan. A running plan pauses during
        review. Accepted completed steps keep their progress, and rejected completed steps
        can be replaced from the current screen. Earlier actions stay applied. ``approve``
        continues. Rejections apply to this request, including its automatic repair steps.
        ``note`` is the user's explanation; the planner's AI plugins may use it.
        A host can supply its interpretation as an ordered list of ``revised_intents``.
        With ``require_guidance``, an unresolved note leaves the current plan in place.
        A change to ``ui_preferences`` reopens unfinished steps for route selection.
        Values the user typed are kept. Revising a denied plan creates a new
        proposal without carrying any progress from the denied run.
        """
        proposal, state = self.proposal, self.state
        annotate(clew_rejected=len(rejected), clew_note=note)

        # Kept explicit: zero differs from None
        if denied_plan is None and proposal is None and state is None:  # colint: ignore[API-006]
            denied_plan = self.latest_denied_plan

        if denied_plan is not None:  # colint: ignore[API-006] - zero differs from None
            archived, _ = self._denied_plan(denied_plan)
            fresh = self._new_proposal(
                self.planner.replan(
                    archived, rejected, self._observe(), note=note, fresh=True,
                    revised_intents=revised_intents, require_guidance=require_guidance,
                    ui_preferences=ui_preferences,
                    matching=self.default_matching if matching is None else matching,
                ),
                None,
            )
            self._review_feedback(RevisionFeedback(tuple(sorted(set(rejected)))))

            return fresh

        if proposal is not None:
            base, done, revision = proposal.plan, proposal.done, proposal.revision + 1
            carry = self._carry
        elif state is not None and self._plan is not None:
            base = replace(
                self._plan,
                intents=state.intents,
                steps=tuple(t.planned for t in state.steps),
                rejections=state.rejections,
            )
            done = frozenset(i for i, t in enumerate(state.steps) if t.done)
            revision = state.revision + 1
            carry = {i: (t.progress, t.key) for i, t in enumerate(state.steps) if t.done}
        else:
            raise ValueError("there is no plan to revise")

        ran = [base.steps[i].ref for i in done if base.steps[i].step is not None]
        feedback = RevisionFeedback(tuple(sorted(set(rejected))))

        try:
            plan = self.planner.replan(
                base, rejected, self._observe(), note=note, ran=ran,
                revised_intents=revised_intents, require_guidance=require_guidance,
                ui_preferences=ui_preferences, completed=done,
                matching=self.default_matching if matching is None else matching,
            )
        except RevisionNeedsGuidance as error:
            self._review_feedback(replace(feedback, reason=str(error)))

            raise

        if proposal is None and state is not None:
            self._typed = {**state.bindings, **self._typed}

            if state.status is not PlanStatus.DONE:
                self.tracker.pause(state, "plan under review")

            self._resume = state

        rejected_indexes = set(rejected)
        accepted = {i: progress for i, progress in carry.items() if i not in rejected_indexes}
        self._carry = _carry_over(accepted, base, plan)

        for slot, value in plan.typed_values.items():
            if base.typed_values.get(slot) != value:
                self._typed.pop(slot, None)  # the correction names a newer record

        plan = _identified(plan, base, rejected_indexes)
        revised = self._propose(plan, revision)
        self._review_feedback(feedback)

        return revised

    @property
    def latest_denied_plan(self) -> int | None:
        """The ID of the most recently denied plan still held, or None."""
        return next(reversed(self._denied), None)

    @property
    def reapproved_plan(self) -> int | None:
        """The ID of the denied plan that was re-approved as the current one, or None."""
        approval = self._reapproved

        return approval[0] if approval and approval[1] is self.state else None

    def _denied_plan(self, number: int) -> tuple[Plan, TrackerState]:
        if type(number) is not int or number not in self._denied:
            raise ValueError("No denied plan has this ID.")

        return self._denied[number]

    @traced("clew.session.deny")
    @_serialized
    def deny(self) -> int:
        """Stop the approved plan and retain its progress for explicit re-approval."""
        state, plan = self.state, self._plan

        if state is None or plan is None or self.proposal is not None:
            raise ValueError("There is no approved plan to deny.")

        self.tracker.pause(state, "denied")
        state.approved = None
        number = self._next_denial
        self._next_denial += 1
        self._denied[number] = (
            replace(plan, intents=state.intents, steps=tuple(t.planned for t in state.steps)),
            state,
        )
        self.state, self._plan, self._pending_gap = None, None, None
        self._reapproved = None
        self._typed.clear()
        self._review_feedback(None)
        self.views.clear()
        state_change(f"session.denied_plan.{number}", "approved", "denied")

        return number

    @traced("clew.session.reapprove")
    @_serialized
    def reapprove(self, number: int) -> list[TrackerEvent]:
        """Make a denied plan active again without replaying its completed steps."""
        plan, state = self._denied_plan(number)
        del self._denied[number]
        self.discard()
        self.state, self._plan, self._pending_gap = state, plan, None
        self._typed = dict(state.bindings)
        self._reapproved = (number, state)
        self.views._begin(False)
        state_change(f"session.denied_plan.{number}", "denied", "approved")

        if self.tracker.stepwise or state.status is PlanStatus.DONE:
            return []

        return self._run(self.tracker.resume(state))

    @traced("clew.session.clear_denied_plans")
    @_serialized
    def clear_denied_plans(self) -> None:  # noqa: DC04 - called by the host when clearing chat
        """Release denied plans when their conversation ends."""
        state_change("session.denied_plans", len(self._denied), 0)
        self._denied.clear()
        self._reapproved = None

    @traced("clew.session.discard")
    @_serialized
    def discard(self) -> None:
        """Drop the proposal under review. A running plan stays paused; ``turn(RESUME)`` goes on."""
        if self.proposal is not None:
            state_change("session.proposal", self.proposal.revision, "discarded")

        self.proposal, self._resume, self._carry = None, None, {}
        self._review_feedback(None)
        self.views._prune()

    def _approvable_proposal(self) -> Proposal:
        """Return the proposal under review, or say why it cannot be approved."""
        proposal = self.proposal

        if proposal is None:
            raise ValueError("there is no proposed plan to approve")

        if proposal.plan.cancelled:
            raise ValueError("The request was cancelled. There is nothing to approve.")

        if self.revision_feedback and self.revision_feedback.reason:
            raise ValueError("Resolve the pending correction before approving this plan.")

        return proposal

    @traced("clew.session.approve")
    @_serialized
    def approve(self, *, auto_run: bool = False) -> list[TrackerEvent]:
        """The user likes the proposed plan: start it."""
        proposal = self._approvable_proposal()

        self._review_feedback(None)
        state_change("session.proposal", proposal.revision, "approved")

        if proposal.plan.requires_review:
            proposal = replace(proposal, plan=replace(proposal.plan, requires_review=False))

        plan, bindings = proposal.plan, proposal.bindings

        if auto_run and (missing := proposal.unbound.keys() | proposal.defaults):
            plan = replace(plan, deferred_slots=plan.deferred_slots | missing)
            bindings = {slot: value for slot, value in bindings.items() if slot not in missing}

        resume, carry = self._resume, self._carry

        if resume is None:
            events = self.start_plan(plan, bindings, auto_run=auto_run)

            if self.state is not None:
                self.state.revision = proposal.revision

            return events

        self.proposal = None
        state = self.tracker.start(plan, bindings)
        state.revision = proposal.revision
        state.require_user_input = auto_run or resume.require_user_input

        for i, (progress, _) in carry.items():
            state.steps[i] = replace(state.steps[i], progress=progress)

        kept = {key: state.steps[i].key for i, (_, key) in carry.items()}
        state.carry_attempts(resume, kept)
        self.views._keep_runs(kept)
        state.seen, state.layout = resume.seen, resume.layout.carried(kept)
        self.state, self._plan = state, plan
        self.views._prune()
        self._resume, self._carry, self._pending_gap = None, {}, None
        state_change("session.plan", "revised", "resumed")

        if self.tracker.stepwise and state.current is not None:
            return self._run_until_blocked(state) if auto_run else []

        return self._run(self.tracker.resume(state))

    @traced("clew.session.bind")
    @_serialized
    def bind(self, values: Iterable[tuple[str, object]]) -> Proposal | None:
        """Bind slot and value pairs typed by the user or filled in by the host's AI.

        For example ``[("shot", "sh0040")]``. Updates the proposal under review, or the
        running plan (steps that already ran are not redone).

        Returns:
            The updated proposal, if any.

        """
        typed = {k: str(v) for k, v in values}
        annotate(clew_slots=",".join(sorted(typed)))
        plan = self.proposal.plan if self.proposal else self._plan

        if plan and typed.keys() & _outputs(plan):
            raise ValueError("Generated outputs must be verified by the host.")

        if plan and any(k in plan.bindings and plan.bindings[k] != v for k, v in typed.items()):
            raise ValueError("Use a new request to change a verified record or value.")

        running = self._resume if self.proposal else self.state

        if running and any(
            typed[slot] != running.bindings[slot]
            for slot in running.deferred_slots & typed.keys() & running.bindings.keys()
        ):
            raise ValueError("Use a new request to change a resolved slot.")

        if plan and any(s.pending for s in plan.steps):
            resolved = self.planner.bind_choice(plan, self._observe(), typed, allow_partial=True)

            if resolved is None:
                raise ValueError("Provide valid IDs for the choice and any missing parent.")

            resolved = _bound(plan, resolved)

            if self.proposal is not None:
                return self._propose(resolved, self.proposal.revision)

            if self.state is not None:
                self.state.steps = [
                    replace(s, planned=p)
                    for s, p in zip(self.state.steps, resolved.steps, strict=True)
                ]
                self.state.bindings.update(resolved.bindings)
                self._plan = resolved

                if resolved.steps[0].pending:
                    state_change("plan.choice", "unbound", "partial")

                    if self.state.question and self._pending_gap and self._pending_gap.choice:
                        self.state.question = replace(
                            self.state.question,
                            text=f"Which {self._pending_gap.choice} should I use?",
                        )
                else:
                    state_change("plan.choice", "unbound", "user")

            return None

        if self.proposal is not None:
            self._typed.update(typed)

            return self._propose(self.proposal.plan, self.proposal.revision)

        if self.state is not None:
            for slot, value in typed.items():
                state_change(f"plan.binding.{slot}", self.state.bindings.get(slot), value)

            self.state.bindings.update(typed)

        return None

    def _propose(self, plan: Plan, revision: int) -> Proposal:
        values = {**plan.typed_values, **self._typed}
        values.update(plan.bindings)
        outputs = _outputs(plan)

        if not self._resume and values.keys() & outputs:
            raise ValueError("Generated outputs must be verified by the host.")

        defaults: set[str] = set()
        needed: dict[str, int] = {}

        for i, planned in enumerate(plan.steps):
            if planned.step is None or planned.scenario is None or i in self._carry:
                continue

            if planned.pending:
                values.update(planned.pending.values)

            scenario = self.planner.lib.scenarios.get(planned.scenario)

            for slot in sorted(slots_of(planned.step) - outputs):
                if slot in values:
                    continue

                example = scenario.examples[0] if scenario and scenario.examples else {}

                if (
                    self._use_example_defaults
                    and not planned.pending
                    and slot in example
                    and slot not in plan.deferred_slots | plan.unsafe_samples
                ):
                    values[slot] = example[slot]
                    defaults.add(slot)
                else:
                    needed.setdefault(slot, i)

        proposal = Proposal(
            plan, values, frozenset(defaults), needed, revision, frozenset(self._carry),
            {i: progress for i, (progress, _) in self._carry.items()},
        )
        before = self.proposal.revision if self.proposal else None
        state_change("session.proposal", before, revision)
        self.proposal = proposal
        self.views._prune()

        return proposal

    def _starting_bindings(
        self, plan: Plan, bindings: Mapping[str, object] | None
    ) -> Mapping[str, object] | None:
        """Choose the slot values a plan starts with, adding example defaults if enabled."""
        if any(s.pending for s in plan.steps):
            bindings = {**plan.pending_values, **plan.bindings}
        elif self._use_example_defaults:
            values = {**plan.typed_values, **(bindings or {})}

            for planned in plan.steps:
                if planned.step is None or planned.scenario is None:
                    continue

                scenario = self.planner.lib.scenarios.get(planned.scenario)

                if scenario and scenario.examples:
                    defaultable = (
                        slots_of(planned.step) - plan.deferred_slots - plan.unsafe_samples
                    )

                    for slot in defaultable & scenario.examples[0].keys():
                        values.setdefault(slot, scenario.examples[0][slot])

            bindings = values

        return bindings

    @traced("clew.session.start_plan")
    @_serialized
    def start_plan(
        self, plan: Plan, bindings: Mapping[str, object] | None = None, *, auto_run: bool = False
    ) -> list[TrackerEvent]:
        """Run a plan from ``Planner.plan_request`` without a review step.

        ``bindings`` may come from the plan. One that needs review becomes ``proposal`` instead.
        """
        if plan.cancelled:
            self.discard()

            return []

        if _outputs(plan).intersection({**plan.typed_values, **plan.bindings, **(bindings or {})}):
            raise ValueError("Generated outputs must be verified by the host.")

        missing = plan.unsafe_samples.difference(
            plan.typed_values, plan.bindings, bindings or {}, plan.deferred_slots
        )

        if plan.requires_review or (missing and any(
            item.step is not None and missing.intersection(slots_of(item.step))
            for item in plan.steps
        )):
            # Resolve suggestions and ambiguous names before executing even the first step.
            self._new_proposal(plan, bindings)

            return []

        bindings = self._starting_bindings(plan, bindings)

        if (
            not plan.plan_id or not self.proposal or self.proposal.plan.plan_id != plan.plan_id
        ):
            plan = _identified(plan)

        preserve_previews = self.proposal is not None and self.proposal.plan is plan
        revision = self.proposal.revision if self.proposal and (
            preserve_previews or (plan.plan_id and self.proposal.plan.plan_id == plan.plan_id)
        ) else 0
        self._review_feedback(None)
        self.proposal, self._resume, self._carry = None, None, {}
        self._plan = plan
        self._reapproved = None
        self.state = self.tracker.start(plan, bindings)
        self.state.revision = revision
        self.state.require_user_input = auto_run
        self.views._begin(preserve_previews)
        self._pending_gap = None
        annotate(clew_plan_steps=len(plan.steps), clew_plan_path=" > ".join(plan.path))
        state_change("session.plan", None, "started")

        if not self.tracker.stepwise or self.state.current is None:
            return self.advance()

        return self._run_until_blocked(self.state) if auto_run else []

    def _run_until_blocked(self, state: TrackerState) -> list[TrackerEvent]:
        events: list[TrackerEvent] = []

        while state.status is PlanStatus.ACTIVE:
            new = self.advance()
            events.extend(new)

            if not new or any(event.kind is EventKind.WAITING for event in new):
                break

        return events

    @traced("clew.session.turn")
    @_serialized
    def turn(  # noqa: DC04 - called by the host (chat.py)
        self, kind: Turn, text: str = "", bindings: Mapping[str, object] | None = None
    ) -> list[TrackerEvent]:
        """Apply a plan command. PAUSE leaves unrelated work to the host."""
        annotate(clew_turn_kind=kind.value, clew_message=text)

        if kind is Turn.NEW:
            plan = self.planner.plan_request(
                text, self._observe(), matching=self.default_matching
            )

            return self.start_plan(plan, bindings)

        if kind is Turn.ABANDON:
            state_change("session.plan", "active", "abandoned")

            if self.views.supported:
                self.views.clear()

            self.state = None
            self._pending_gap = None
            self.discard()

            return []

        if kind is Turn.CONTINUE:
            return self.advance()

        if kind is Turn.REVISE:
            self.revise((), text, require_guidance=True)

            return []

        if kind is Turn.RESUME:
            if self.state is not None and self.state.question is not None:
                if self.state.question.kind is QuestionKind.GAP_UNVERIFIED:
                    return self.recheck_gap()

                if self.state.question_id:
                    return []

                return self.answer(True)

            return self._run(self.tracker.resume(self.state)) if self.state is not None else []

        if kind is Turn.PAUSE and self.state is not None:
            if self.state.status is PlanStatus.DONE:
                return []

            self._look_at_layout(automated=False)
            # Ignore unrelated panel changes until the first observation on return.
            self.state.layout.automated = True

            return self.tracker.pause(self.state)

        return []

    @traced("clew.session.supply_gap_input")
    @_serialized
    def supply_gap_input(self, text: str) -> list[TrackerEvent]:  # noqa: DC04 - called by the host (chat.py)
        """Give the open gap a user reply and verify the resulting UI before continuing."""
        gap = self._pending_gap
        state = self.state

        if (
            gap is None
            or state is None
            or state.question is None
            or state.question.kind is not QuestionKind.GAP_UNVERIFIED
        ):
            raise ValueError("there is no gap awaiting input")

        if gap.slots:
            if len(gap.slots) == 1 and text.strip():
                self.bind([(next(iter(gap.slots)), text.strip())])

                return self.recheck_gap()

            return []

        if gap.choice:
            slot = self._needed_choice(state, gap.choice)

            try:
                self.bind([(slot, text.strip())])
            except ValueError:
                return [TrackerEvent(EventKind.ASKED, state.question.text, gap.step)]

            if state.steps[gap.step].planned.pending:
                return [TrackerEvent(
                    EventKind.ASKED, state.question.text, gap.step, question=state.question
                )]

            self._pending_gap = None

            return self._run(self.tracker.resume(state))

        observed = self._observe()
        completed = self._fill(
            GapRequest(gap.step, gap.facts, f"{gap.intent}\nUser replied: {text}", observed.pins)
        )

        if completed and not gap.facts:
            self._pending_gap = None
            state.status, state.question = PlanStatus.NEEDS_GAP, None

            return self._run(self.tracker.gap_done(state))

        return self.recheck_gap()

    @property
    def pending_gap(self) -> GapRequest | None:
        """The gap currently asking for user input."""
        question = self.state.question if self.state else None

        if question and question.kind is QuestionKind.GAP_UNVERIFIED:
            return self._pending_gap

        return None

    @property
    def pending_choice(self) -> str | None:
        """The record ID needed to verify the current choice."""
        gap, state = self.pending_gap, self.state

        if gap and gap.choice and state:
            return self._needed_choice(state, gap.choice)

        return None

    @traced("clew.session.recheck_gap")
    @_serialized
    def recheck_gap(self) -> list[TrackerEvent]:
        """Check whether a user interaction supplied the facts of the pending gap."""
        gap, state = self._pending_gap, self.state

        if gap is None or state is None or state.question is None:
            return []

        if state.question.kind is not QuestionKind.GAP_UNVERIFIED:
            return []

        if gap.slots:
            if gap.slots - state.bindings.keys():
                return []

            self._pending_gap = None
            state.status, state.question = PlanStatus.ACTIVE, None

            return self._run(self.tracker.tick(state))

        if not gap.facts:
            return []

        observed = self._observe()

        if gap.choice:
            if state.steps[gap.step].planned.pending:
                values = self._observed_choice(gap.choice, observed)

                if not values:
                    return []

                try:
                    self.bind(values.items())
                except ValueError:
                    return []

            self._pending_gap = None

            return self._run(self.tracker.resume(state))

        if missing_facts(gap.facts, observed_facts(observed)):
            return []

        self._pending_gap = None

        if self.tracker.stepwise and state.steps[gap.step].planned.step is not None:
            # An asynchronous form supplied a prerequisite. Wait for a fresh user command.
            state.status, state.question = PlanStatus.ACTIVE, None

            return [TrackerEvent(EventKind.GAP_FILLED, "Requirement satisfied", gap.step)]

        state.status, state.question = PlanStatus.NEEDS_GAP, None

        return self._run(self.tracker.gap_done(state))

    @traced("clew.session.jump_to")
    @_serialized
    def jump_to(self, index: int) -> list[TrackerEvent]:
        """Continue at step ``index`` (0-based) from wherever the user is now.

        Earlier pending steps are skipped, the screen is re-observed, and
        only what that step needs is added or asked. Works while paused, asking or waiting.
        """
        state = self.state

        if state is None:
            raise ValueError("there is no plan to continue")

        if self.tracker.stepwise and self.proposal:
            raise ValueError("Finish reviewing the proposal before continuing.")

        events = self.tracker.jump(state, index)
        self._pending_gap = None

        return self._run(events)

    @traced("clew.session.advance")
    @_serialized
    def advance(self) -> list[TrackerEvent]:
        """Advance a walkthrough once, or run an automatic session to its next stop."""
        if self.tracker.stepwise and self.state is not None:
            if self.proposal is not None or self.state.question is not None:
                return []

            if self.state.status is PlanStatus.PAUSED:
                return self._run(self.tracker.resume(self.state))

            return self._run(self.tracker.tick(self.state))

        return self._run([])

    @traced("clew.session.external_update")
    def external_update(self, *, auto_continue: bool = False) -> list[TrackerEvent]:
        """Verify ordinary host work or recheck a native wait after a host update.

        Only a resume offer from a waiting plan can trigger automatic execution.
        """
        with self.lock:
            state = self.state
            was_waiting = state is not None and state.status is PlanStatus.WAITING
            events = self.reconcile()

            if (
                auto_continue and was_waiting and state is not None
                and any(e.kind is EventKind.RESUME_OFFERED for e in events)
            ):
                events = [event for event in events if event.kind is not EventKind.RESUME_OFFERED]
                events.extend(self.answer(True, question_id=state.question_id))

                if self.tracker.stepwise and not any(
                    event.kind is EventKind.WAITING for event in events
                ):
                    events.extend(self._run_until_blocked(state))

            return events

    @traced("clew.session.reconcile")
    def reconcile(self, observed: ObservedState | None = None) -> list[TrackerEvent]:
        """Verify a supplied snapshot or observe once. Save only progress or wait changes."""
        with self.lock:
            if not self.state or self.proposal:
                return []

            if self._journal:
                self._journal.check()

            before = self.state.waiting_for
            events = self.tracker.reconcile(self.state, observed)

            if events or before != self.state.waiting_for:
                self.checkpoint("reconcile")

            return events

    @traced("clew.session.recheck")
    @_serialized
    def recheck(self) -> list[TrackerEvent]:
        """Observe a pending dispatch again, without retrying or advancing to another action."""
        if self.state is None or self.proposal is not None:
            raise ValueError("No running plan to check.")

        return self.tracker.recheck(self.state)

    @traced("clew.session.answer")
    @_serialized
    def answer(self, yes: bool, *, question_id: str | None = None) -> list[TrackerEvent]:
        """Answer the open question and continue the plan accordingly."""
        state = self.state
        annotate(clew_answer_yes=yes)

        if state is None or state.question is None:
            raise ValueError("no open question to answer")

        if self.proposal is not None or question_id != state.question_id:
            raise ValueError("The plan question changed. Refresh the current plan.")

        if state.question.kind is QuestionKind.GAP_UNVERIFIED:
            if not yes:
                return self.tracker.pause(state, "gap left unresolved")

            if self._pending_gap is not None and self._pending_gap.choice:
                return self.recheck_gap()

            if events := self.recheck_gap():
                return events

            step = state.steps[state.question.step].planned.step

            if (self.tracker.stepwise or state.require_user_input) and step and step.user_input:
                return self.tracker.pause(state, "required user action still pending")

            self._pending_gap = None

            return self._run(self.tracker.skip_unverified(state))

        return self._run(self.tracker.answer(state, yes, question_id=question_id))

    @staticmethod
    def _needed_choice(state: TrackerState, choice: str) -> str:
        for name, expected in state.steps[0].planned.guard.items():
            if expected is None and name not in state.bindings:
                return name

        return choice

    def _observed_choice(self, slot: str, observed: ObservedState) -> dict[str, str]:
        """A selected fact may supply the short code for a qualified ID."""
        ids = {
            value for fact in observed.facts if fact.name == "selected"
            for name, value in fact.args if name == slot
        } or selected_ids(observed, slot)

        if len(ids) != 1:
            return {}

        values = {slot: next(iter(ids))}

        if self._plan:
            for kind, expected in self._plan.steps[0].guard.items():
                if expected is None and len(parents := selected_ids(observed, kind)) == 1:
                    values[kind] = next(iter(parents))

        return values

    def _choose(
        self, request: GapRequest, observed: ObservedState
    ) -> Plan | GapFillResult | None:
        plan, slot = self._plan, request.choice

        if not plan or not slot:
            return None

        self._fill_detail = ""
        # A parent typed during review has already passed the resolver. A
        # suggestion can use that scope without changing the actual screen.
        parents = {
            k: plan.bindings[k] for k, v in plan.steps[0].guard.items()
            if v is None and k in plan.bindings
        }

        if parents and not isinstance(self.filler, _Chooser):
            # fill() acts on the current screen, where this parent is absent.
            return None

        try:
            with outside("clew.plugin.gap_filler", clew_gap_intent=request.intent,
                      clew_choice=slot, clew_gap_facts=1, clew_gap_pins=len(request.pins)):
                if isinstance(self.filler, _Chooser):
                    context = observed

                    if parents:
                        context = replace(
                            observed,
                            selection={**observed.selection, **parents},
                            facts=observed.facts | {Fact.of("selected", **parents)},
                        )

                    values = self.filler.choose(slot, request.intent, context)
                else:
                    with self._own_changes():
                        filled = self.filler.fill(request.facts, request.intent, request.pins)

                    self._fill_detail = filled.detail
                    annotate(clew_gap_deferred_facts=len(filled.defer_until))

                    if not filled.ok and filled.defer_until:
                        return filled

                    values = self._observed_choice(slot, self._observe()) if filled.ok else None
        except Exception:
            self._fill_detail = "The host could not resolve the requested choice."

            return None

        if not values or not isinstance(values, Mapping):
            return None

        resolved = self.planner.bind_choice(plan, self._observe(), values)

        if resolved is not None:
            resolved = _bound(plan, resolved)
            self._plan = resolved

        return resolved

    def _fill(self, request: GapRequest) -> bool | GapFillResult:
        if self._journal and self.state is not None:
            # An agent may have acted before the connection broke. Never restart
            # an interrupted handoff just because the conversation was reopened.
            pending = TrackerState.from_dict(self.state.to_dict())
            pending.status = PlanStatus.ASKING
            pending.question = Question(
                QuestionKind.GAP_UNVERIFIED, request.step, pending.steps[request.step].key,
                "The host may have acted. Check the result before continuing.",
            )
            self._journal.save(self, "handoff", pending=pending, gap=request)

        try:
            with self._own_changes(), outside(
                "clew.plugin.gap_filler",
                clew_gap_intent=request.intent,
                clew_gap_facts=len(request.facts),
                clew_gap_pins=len(request.pins),
            ):
                result = self.filler.fill(request.facts, request.intent, request.pins)
                annotate(clew_gap_deferred_facts=len(result.defer_until))
        except Exception:
            self._fill_detail = "The host could not complete this request."

            return bool(request.facts)

        self._fill_detail = result.detail

        if request.facts and result.defer_until:
            return result

        return bool(request.facts) or result.ok

    def _run(self, events: list[TrackerEvent]) -> list[TrackerEvent]:
        state = self.state

        if state is None:
            return events

        if state.question is not None and state.question.kind is QuestionKind.GAP_UNVERIFIED:
            return events

        if not self.tracker.stepwise and (
            state.status is not PlanStatus.NEEDS_GAP or not any(event.gap for event in events)
        ):
            events += self.tracker.run(state)

        if state.status is not PlanStatus.NEEDS_GAP:
            return events

        gap = next(event.gap for event in reversed(events) if event.gap is not None)
        detail = ", ".join(sorted(map(str, gap.facts))) or gap.intent

        if gap.slots:
            detail = "a value for " + ", ".join(sorted(gap.slots))

        fill_detail = gap.detail if gap.slots else self._fill_detail
        self._pending_gap = replace(gap, detail=fill_detail)
        reason = f" ({fill_detail})" if fill_detail else ""
        step = state.steps[gap.step].planned.step
        personal = step and step.user_input and (self.tracker.stepwise or state.require_user_input)
        prompt = "Complete the action, then check again." if personal else "Skip this step?"
        question = Question(
            QuestionKind.GAP_UNVERIFIED,
            gap.step,
            state.steps[gap.step].key,
            f"Which {self._needed_choice(state, gap.choice)} should I use?" if gap.choice else
            f"Could not verify {detail}{reason}. {prompt}",
        )
        state.status, state.question = PlanStatus.ASKING, question
        events.append(TrackerEvent(EventKind.ASKED, question.text, gap.step, question=question))

        return events


def _outputs(plan: Plan) -> set[str]:
    """Only a producing step can supply its generated IDs."""
    return {slot for p in plan.steps if p.step for slot in p.step.output_slots}


def preview_keys(steps: Sequence[PlannedStep]) -> list[tuple[int, int]]:
    """Follow the same planned step through renumbering, including repeated occurrences."""
    seen: dict[int, int] = {}
    keys = []

    for step in steps:
        identity = int(step.occurrence_id, 16) if step.occurrence_id else id(step)
        occurrence = seen.get(identity, 0)
        keys.append((identity, occurrence))
        seen[identity] = occurrence + 1

    return keys


def _carry_over(
    carry: Mapping[int, tuple[StepProgress, int]], old: Plan, new: Plan
) -> dict[int, tuple[StepProgress, int]]:
    """Where the steps that already ran sit in the new plan (matched in order)."""
    used: set[int] = set()
    moved: dict[int, tuple[StepProgress, int]] = {}

    for i in sorted(carry):
        before = old.steps[i]

        for j, after in enumerate(new.steps):
            if j in used or after.ref != before.ref:
                continue

            if before.facts != after.facts or before.guard != after.guard:
                continue  # The same action on a different record still needs to run.

            if after.step is None and after.intent != before.intent:
                continue

            used.add(j)
            moved[j] = carry[i]

            break

    return moved


def _retained_ids(plan: Plan, previous: Plan | None, rejected: set[int] | None) -> dict[int, str]:
    """Map each new step index to the occurrence ID it keeps from ``previous``."""
    retained: dict[int, str] = {}

    if previous:
        eligible = {
            i: (StepProgress.PENDING, i)
            for i in range(len(previous.steps))
            if not rejected or i not in rejected
        }

        for new, (_, old) in _carry_over(eligible, previous, plan).items():
            retained[new] = previous.steps[old].occurrence_id

    return retained


def _identified(plan: Plan, previous: Plan | None = None, rejected: set[int] | None = None) -> Plan:
    """Use the same one-to-one matching as progress carried through revision."""
    retained = _retained_ids(plan, previous, rejected)

    steps = tuple(
        replace(step, occurrence_id=retained.get(i) or uuid4().hex)
        for i, step in enumerate(plan.steps)
    )

    return replace(plan, plan_id=previous.plan_id if previous else uuid4().hex, steps=steps)


def _bound(plan: Plan, resolved: Plan) -> Plan:
    """Resolving the value of an existing choice keeps its position and identity."""
    steps = tuple(
        replace(after, occurrence_id=before.occurrence_id)
        for before, after in zip(plan.steps, resolved.steps, strict=True)
    )

    return replace(resolved, plan_id=plan.plan_id, steps=steps)
