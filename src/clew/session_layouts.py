"""Review and save the screen a user prefers for the plan they are running."""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from clew.model import WidgetChange, WidgetChangeKind
from clew.step_layouts import (
    StepLayout,
    StepLayoutStore,
    panel_change,
    panel_state,
    step_fingerprint,
)
from clew.telemetry import annotate, state_change, traced

if TYPE_CHECKING:
    from clew.planning import PlannedStep
    from clew.session import Session

__all__ = ["LayoutReview", "SessionLayouts"]

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LayoutReview:
    """What "Prefer layout" would save. Nothing has been saved yet."""

    changes: Mapping[int, tuple[WidgetChange, ...]]
    """Index of the step where each change starts -> the changes."""
    steps: tuple[int, ...]
    """Steps the user can choose as a start: the guided steps finished so far."""
    notes: tuple[str, ...] = ()
    """What will not be saved, and why."""


class SessionLayouts:
    """Step layouts of one session, as ``session.layouts``. Step indexes start at 0."""

    def __init__(self, session: Session, store: StepLayoutStore | None) -> None:
        """Use ``store`` to keep layouts, if there is one."""
        self._session = session
        self._store = store
        self._review: tuple[object, LayoutReview] | None = None

    @property
    def supported(self) -> bool:
        """The host can save step layouts."""
        return self._store is not None

    @property
    def review(self) -> LayoutReview | None:
        """The open review. It closes when the plan moves on."""
        if self._review and self._review[0] == self._moment():
            return self._review[1]

        return None

    def refresh(self) -> None:
        """Read the saved layouts again. A damaged file never stops the plan."""
        # A session can refresh its planner with or without a saved layout store.
        if self._store is None:  # colint: ignore[API-001]
            return

        try:
            layouts = self._store.load()
        except (OSError, ValueError) as error:
            annotate(clew_layout_error=str(error))
            _log.warning('saved step layouts were ignored: "%s"', error)
            layouts = {}

        self._session.planner.use_layouts(layouts.items())

    def at(self, steps: Sequence[PlannedStep], index: int) -> list[WidgetChange]:
        """The saved changes that cover this step."""
        if self._store is None:
            return []

        held = self._session.planner.lib.layouts_at(steps, index)

        return [change for _, change in held.values()]

    def outdated(self, planned: PlannedStep) -> bool:
        """This step changed after its layout was saved, so the layout is not used."""
        return planned.ref in self._session.planner.lib.outdated_layouts

    @traced("clew.layout.review")
    def open_review(self) -> LayoutReview:
        """List what the user changed by hand during this plan and the step where it started."""
        session = self._session

        with session.lock:
            self._required()
            state = session.state

            if state is None or session.proposal is not None:
                raise ValueError("Start a plan before saving a layout.")

            observed = session._observe()
            session.tracker.look(state, observed)
            screen, notes = state.layout.screen, state.layout

            if screen is None:
                raise RuntimeError("The current layout has no screen.")

            steps = [s.planned for s in state.steps]
            end = len(steps) if state.current is None else state.current
            # A layout belongs to a shipped step, so a gap hands its changes to the one before.
            guided = [i for i in range(end) if steps[i].step is not None]
            position = {tracked.key: i for i, tracked in enumerate(state.steps)}
            pinned = {pin.target.widget for pin in observed.pins}
            changes: dict[int, list[WidgetChange]] = {}
            messages: list[str] = []

            for widget, note in sorted(notes.panels.items()):
                if not notes.by_user(widget):
                    continue

                now = panel_state(widget, screen)
                start = position.get(note.step, 0)
                before = [i for i in guided if i <= start]

                if not before or (note.planned is None and now != "open"):
                    continue

                step = steps[before[-1]].step

                if step is None:
                    raise RuntimeError("A guided position has no step.")

                change = panel_change(widget, now, observed.placed.get(widget))

                if change.kind in (WidgetChangeKind.HIDE, WidgetChangeKind.COLLAPSE) and any(
                    target is not None and target.widget == widget
                    for target in (step.action_target, step.explanation_target)
                ):
                    messages.append(f"{widget} stays open because step {before[-1] + 1} uses it.")

                    continue

                if not session.planner.accepts_layout(steps[before[-1]].ref):
                    messages.append(
                        f"{widget} is not saved: the app sets the layout of step {before[-1] + 1}."
                    )

                    continue

                if widget in pinned:
                    messages.append(f"The pin on {widget} is not saved.")

                changes.setdefault(before[-1], []).append(change)

            review = LayoutReview(
                {i: tuple(found) for i, found in sorted(changes.items())},
                tuple(i for i in guided if session.planner.accepts_layout(steps[i].ref)),
                tuple(messages),
            )
            annotate(clew_layout_changes=sum(map(len, review.changes.values())))
            self._review = self._moment(), review

            return review

    @traced("clew.layout.prefer")
    def prefer(self, starts: Mapping[str, int]) -> int:
        """Save the reviewed panels in ``starts`` (panel -> index of the step it starts at).

        Leaving a panel out drops it, so an empty mapping closes the review. Returns how many were
        saved.
        """
        session = self._session

        with session.lock:
            store, review = self._required(), self.review

            if review is None or session.state is None:
                raise ValueError("The plan moved on. Review the layout again before saving.")

            reviewed = {c.widget: c for found in review.changes.values() for c in found}

            if unknown := starts.keys() - reviewed.keys():
                raise ValueError(f"Not in the reviewed layout: {', '.join(sorted(unknown))}")

            if wrong := {i for i in starts.values() if i not in review.steps}:
                raise ValueError(f"A layout cannot start at step {min(wrong) + 1}.")

            if starts:
                saved = dict(store.load())
                steps = [s.planned for s in session.state.steps]
                # A panel has one saved place per plan, so an earlier choice gives way.
                self._drop(saved, starts.keys(), steps)

                for widget, index in sorted(starts.items()):
                    template = session.planner.lib.steps[_key(steps[index])]
                    mark = step_fingerprint(template)
                    old = saved.get(steps[index].ref)
                    kept = old.changes if old is not None and old.saved_for == mark else ()
                    saved[steps[index].ref] = StepLayout((*kept, reviewed[widget]), mark)

                self._save(store, saved)
                session.state.layout.settle(starts)
                # The screen already looks like this, so the running plan has used them.
                session.state.layout.applied.update(
                    session.state.steps[i].key for i in starts.values()
                )

            self._review = None

            return len(starts)

    @traced("clew.layout.forget")
    def forget(self, index: int) -> int:
        """Return this step to its original layout. Returns how many panels that covered."""
        session = self._session

        with session.lock:
            store = self._required()
            steps = session.views._steps()

            if not 0 <= index < len(steps):
                raise ValueError("No step exists with that number.")

            widgets = [change.widget for change in self.at(steps, index)]
            saved = dict(store.load())

            if self.outdated(steps[index]):
                for ref in self._copies(steps[index]):
                    saved.pop(ref, None)
            elif not widgets:
                raise ValueError("This step already uses its original layout.")

            self._drop(saved, widgets, steps[: index + 1])
            self._save(store, saved)

            return len(widgets)

    # ------------------------------------------------------------------ helpers

    def _required(self) -> StepLayoutStore:
        if self._store is None:
            raise ValueError("This host does not save layouts.")

        return self._store

    def _moment(self) -> object:
        """Changes when the plan moves on, which makes an open review out of date."""
        state = self._session.state

        return id(state), state.current if state else None, self._session.proposal is None

    def _copies(self, planned: PlannedStep) -> set[str]:
        return self._session.planner.copies(planned.ref)

    def _drop(
        self, saved: dict[str, StepLayout], widgets: Collection[str], steps: Sequence[PlannedStep],
    ) -> None:
        for ref in {ref for planned in steps for ref in self._copies(planned)}:
            if ref in saved:
                kept = tuple(c for c in saved[ref].changes if c.widget not in widgets)

                if kept:
                    saved[ref] = StepLayout(kept, saved[ref].saved_for)
                else:
                    del saved[ref]

    def _save(self, store: StepLayoutStore, saved: Mapping[str, StepLayout]) -> None:
        before = len(store.load())
        store.save(saved)
        state_change("step_layouts", before, len(saved))
        self._session.planner.use_layouts(saved.items())


def _key(planned: PlannedStep) -> tuple[str, str]:
    scenario, _, step = planned.ref.rpartition("/")

    return scenario, step
