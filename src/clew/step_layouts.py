"""A user's preferred screen for a walkthrough, saved apart from the scenarios.

A step layout is a sparse change to one shipped step: which panels to show, hide, collapse or
expand, and an optional neighbour. It uses the same words as a layout sidecar and never edits one.
The tracker applies it when the step runs. It then holds until a later step changes that panel, so
the plan and the ranking stay the same.

``StepLayoutFile`` keeps them in the user's folder. ``LayoutNotes`` remembers, while a plan runs,
which panels the user changed by hand and during which step.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NotRequired, Protocol, TypedDict

import yaml

from clew.model import ObservedState, Screen, Step, WidgetChange, WidgetChangeKind
from clew.telemetry import annotate, span

__all__ = [
    "LayoutNotes",
    "LayoutNotesData",
    "StepLayout",
    "StepLayoutFile",
    "StepLayoutStore",
    "panel_change",
    "panel_state",
    "step_fingerprint",
]

_VERSION = "1.0.0"
_FILE_NAME = "step-layouts.yaml"
_KINDS = {kind.value: kind for kind in WidgetChangeKind}
_HEADER = "# Screen preferences saved with \"Prefer layout\". Delete an entry to undo it.\n"

# --------------------------------------------------------------------------- while a plan runs


_CHANGES = {
    "open": WidgetChangeKind.SHOW,
    "collapsed": WidgetChangeKind.COLLAPSE,
    "hidden": WidgetChangeKind.HIDE,
}


@dataclass(frozen=True)
class StepLayout:
    """The panel changes a user wants for one step."""
    changes: tuple[WidgetChange, ...]
    """At most one change per panel."""
    saved_for: str
    """Fingerprint of the step when this was saved. If the step changed, the layout is ignored."""


class StepLayoutStore(Protocol):
    """Where a host keeps step layouts, keyed by ``scenario/step``. It decides who owns them."""

    def load(self) -> Mapping[str, StepLayout]:
        """Return the saved layouts."""

    def save(self, layouts: Mapping[str, StepLayout]) -> None:
        """Replace the saved layouts."""


class StepLayoutFile:
    """Keeps step layouts in one file inside ``folder`` (normally the user's scenario folder)."""

    def __init__(self, folder: Path | str) -> None:
        """Use the layout file in ``folder``."""
        self.path = Path(folder) / _FILE_NAME

    def load(self) -> dict[str, StepLayout]:
        """The saved layouts, or none if the file is missing. ``ValueError`` if it is damaged."""
        with span("clew.load.step_layouts", clew_path=self.path.as_posix()):
            try:
                text = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return {}

            try:
                layouts = _parse(yaml.safe_load(text))
            except (yaml.YAMLError, ValueError) as error:
                raise ValueError(f"{self.path}: {error}") from error

            annotate(clew_layout_count=len(layouts))

            return layouts

    def save(self, layouts: Mapping[str, StepLayout]) -> None:
        """Write the layouts, replacing the file only once the new one is complete."""
        with span(
            "clew.write.step_layouts",
            clew_path=self.path.as_posix(), clew_layout_count=len(layouts),
        ):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # A crash while writing must not cost the user the layouts they already have.
            draft = self.path.with_suffix(".tmp")
            draft.write_text(_render(layouts), encoding="utf-8")
            os.replace(draft, self.path)


class _PanelData(TypedDict):
    step: int
    planned: NotRequired[str]
    moved: NotRequired[bool]


class LayoutNotesData(TypedDict):
    """``LayoutNotes`` in its JSON form."""
    panels: dict[str, _PanelData]
    visible: list[str] | None
    collapsed: list[str]
    placed: dict[str, str]
    applied: list[int]
    automated: bool


@dataclass(frozen=True)
class _Panel:
    step: int
    """Key of the step during which the panel last changed."""
    planned: str | None = None
    """How the plan left the panel, if the user changed that by hand."""
    moved: bool = False


@dataclass
class LayoutNotes:
    """Who last changed each panel during this plan: the plan or the user."""

    panels: dict[str, _Panel] = field(default_factory=dict)
    screen: Screen | None = None
    """The screen at the last look."""
    placed: dict[str, str] = field(default_factory=dict)
    applied: set[int] = field(default_factory=set)
    """Keys of the steps whose saved layout this run already used."""
    automated: bool = False
    """Exclude the next panel changes from preferences during automation or unrelated work."""

    def look(self, observed: ObservedState, step: int | None) -> None:
        """Note what changed since the last look. ``step`` is the key of the last finished step."""
        screen = Screen(observed.visible, observed.collapsed)
        before, placed = self.screen, self.placed
        self.screen, self.placed = screen, dict(observed.placed)

        if before is None or step is None:  # colint: ignore[API-006] - zero differs from None
            return

        for widget in before.visible | screen.visible:
            old, new = panel_state(widget, before), panel_state(widget, screen)
            note = self.panels.get(widget)

            if old != new:
                if self.automated:
                    self.panels[widget] = _Panel(step)

                    continue

                planned = note.planned if note and note.planned else old
                self.panels[widget] = _Panel(
                    step, None if planned == new else planned, bool(note and note.moved)
                )

            if self.automated or new == "hidden":
                continue

            if widget in observed.placed and observed.placed[widget] != placed.get(widget):
                # It still belongs to the step that opened it.
                note = self.panels.get(widget) or _Panel(step)
                self.panels[widget] = replace(note, moved=True)

    def by_user(self, widget: str) -> bool:
        """Whether the user has changed ``widget`` by hand."""
        note = self.panels.get(widget)

        return note is not None and (note.planned is not None or note.moved)

    def settle(self, widgets: Iterable[str]) -> None:
        """The user saved these, so they are no longer differences."""
        for widget in widgets:
            if widget in self.panels:
                self.panels[widget] = _Panel(self.panels[widget].step)

    def rerun(self, steps: Iterable[int]) -> None:
        """These steps will run again and may use their layouts again."""
        self.applied.difference_update(steps)

    def carried(self, keys: Mapping[int, int]) -> LayoutNotes:
        """Follow the steps a revised plan kept (old key to new)."""
        last = max(keys.values(), default=None)
        panels = {
            widget: replace(note, step=keys.get(note.step, last))
            for widget, note in self.panels.items()
            if last is not None
        }

        return LayoutNotes(
            panels, self.screen, dict(self.placed),
            {keys[key] for key in self.applied if key in keys}, self.automated,
        )

    def to_dict(self) -> LayoutNotesData:
        """Return the notes as JSON-compatible data."""
        panels = self._panel_data()

        return {
            "panels": panels,
            "visible": sorted(self.screen.visible) if self.screen else None,
            "collapsed": sorted(self.screen.collapsed) if self.screen else [],
            "placed": dict(self.placed),
            "applied": sorted(self.applied),
            "automated": self.automated,
        }

    def _panel_data(self) -> dict[str, _PanelData]:
        """Describe each noted panel, leaving out unset fields."""
        panels: dict[str, _PanelData] = {}

        for widget, note in sorted(self.panels.items()):
            panels[widget] = {"step": note.step}

            if note.planned is not None:
                panels[widget]["planned"] = note.planned

            if note.moved:
                panels[widget]["moved"] = True

        return panels

    @classmethod
    def from_dict(cls, data: LayoutNotesData) -> LayoutNotes:
        """Rebuild the notes from ``to_dict`` output."""
        visible = data["visible"]

        return cls(
            {
                widget: _Panel(note["step"], note.get("planned"), note.get("moved", False))
                for widget, note in data["panels"].items()
            },
            None if visible is None else Screen(frozenset(visible), frozenset(data["collapsed"])),
            dict(data["placed"]), set(data["applied"]), data["automated"],
        )


def step_fingerprint(step: Step) -> str:
    """Identify what a saved layout depends on: the step's targets and its own layout."""
    data = [
        str(step.action_target), str(step.explanation_target),
        [[c.kind.value, c.widget, c.next_to] for c in step.changes],
    ]

    return hashlib.sha256(json.dumps(data).encode("utf-8")).hexdigest()[:16]


def _render(layouts: Mapping[str, StepLayout]) -> str:
    steps: dict[str, dict[str, object]] = {}

    for ref, layout in sorted(layouts.items()):
        body: dict[str, object] = {"saved_for": layout.saved_for}

        for name, kind in _KINDS.items():
            chosen = sorted((c for c in layout.changes if c.kind is kind), key=lambda c: c.widget)

            if chosen and any(c.next_to for c in chosen):
                body[name] = {
                    c.widget: {"next_to": c.next_to} if c.next_to else None for c in chosen
                }
            elif chosen:
                body[name] = [c.widget for c in chosen]

        steps[ref] = body

    document = {"__version__": _VERSION, "steps": steps}

    return _HEADER + yaml.safe_dump(document, sort_keys=False, allow_unicode=True)


def _steps_mapping(document: dict[object, object]) -> dict[object, object]:
    """Return the document's ``steps``, which may be empty or absent."""
    steps = document.get("steps") or {}

    if not isinstance(steps, dict):
        raise ValueError("steps must be a mapping")

    return steps


def _parse(document: object) -> dict[str, StepLayout]:
    if document is None:
        return {}

    if not isinstance(document, dict) or document.keys() - {"__version__", "steps"}:
        raise ValueError("expected only __version__ and steps")

    if document.get("__version__") != _VERSION:
        raise ValueError(f"unsupported version {document.get('__version__')!r}")

    steps = _steps_mapping(document)

    return {str(ref): _parse_step(str(ref), body) for ref, body in steps.items()}


# wanna-split: ignore[WS201]  # the loop is this helper's job
def _parse_changes(ref: str, body: dict[object, object]) -> list[WidgetChange]:
    """Read the panel changes that step ``ref`` lists, by kind."""
    changes: list[WidgetChange] = []

    for name, kind in _KINDS.items():
        listed = body.get(name) or []

        if not isinstance(listed, list | dict):
            raise ValueError(f"{ref}: {name} must list panels")

        for widget in listed:
            hint = listed[widget] if isinstance(listed, dict) else None

            if hint is not None and (not isinstance(hint, dict) or hint.keys() != {"next_to"}):
                raise ValueError(f"{ref}: {widget} accepts only next_to")

            changes.append(WidgetChange(kind, str(widget), str(hint["next_to"]) if hint else None))

    return changes


def _parse_step(ref: str, body: object) -> StepLayout:
    if not isinstance(body, dict) or not isinstance(body.get("saved_for"), str):
        raise ValueError(f"{ref}: saved_for is missing")

    if unknown := body.keys() - {"saved_for", *_KINDS}:
        raise ValueError(f"{ref}: unknown keys {sorted(map(str, unknown))}")

    # wanna-split: ignore[WS201]  # parse, then refuse duplicates; already short
    changes = _parse_changes(ref, body)

    if len({c.widget for c in changes}) != len(changes):
        raise ValueError(f"{ref}: a panel is listed twice")

    return StepLayout(tuple(changes), body["saved_for"])


def panel_state(widget: str, screen: Screen) -> str:
    """Return ``hidden``, ``collapsed`` or ``open`` for ``widget``."""
    if widget not in screen.visible:
        return "hidden"

    return "collapsed" if widget in screen.collapsed else "open"


def panel_change(widget: str, state: str, next_to: str | None) -> WidgetChange:
    """The change that brings ``widget`` to ``state``. Only an open panel has a neighbour."""
    return WidgetChange(_CHANGES[state], widget, next_to if state == "open" else None)
