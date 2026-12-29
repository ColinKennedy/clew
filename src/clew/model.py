"""Core data model: scenarios, chunks, steps, facts, targets, pins and observed UI state.

Everything here is plain data. Loading (C1), slot binding (C2), planning (C3) and ranking (C4)
build on these types but live elsewhere.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace

from clew.schemes import parse_reference
from clew.visibility import Visibility

__all__ = [
    "WILDCARD",
    "Chunk",
    "Fact",
    "ObservedState",
    "Pin",
    "PinScope",
    "Placement",
    "Scenario",
    "Screen",
    "Step",
    "Target",
    "WidgetChange",
    "WidgetChangeKind",
]


WILDCARD = "*"
"""Fact argument value meaning "any value": "a version is selected" -> ``selected(version=*)``."""

_TARGET_ADDRESS = re.compile(r"(\w+)(?:/(\w+)(?:\[([^\[\]]+)\])?)?")


@dataclass(frozen=True, order=True)
class Fact:
    """A structured statement that is true or not, e.g. ``selected(shot=<shot>)``.

    Used for a step's *requires* and *results in*, and for the facts a driver observes.
    Argument values may hold data-slot placeholders such as ``<shot>`` until bound.
    Arguments are stored sorted by name so equal facts compare and hash equal.

    An argument value of ``*`` (``WILDCARD``) is a pattern: ``selected(version=*)`` is
    satisfied by ``selected(version=v003)``. Matching is one way: a wildcard requirement is met
    by any concrete value, but a concrete requirement is not met by a wildcard fact (knowing
    "some version is selected" doesn't tell you *which*). See ``matches``.
    """

    name: str
    args: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        """Sort the arguments so that equal facts compare equal."""
        object.__setattr__(self, "args", tuple(sorted(self.args)))

    @classmethod
    def of(cls, name: str, **args: str) -> Fact:
        """Build a fact from keyword arguments: ``Fact.of("selected", shot="sh0040")``."""
        return cls(name, tuple(args.items()))

    @classmethod
    def parse(cls, text: str) -> Fact:
        """Parse the ``str()`` form back: ``"selected(shot=<shot>)"`` or ``"logged_in()"``.

        Values can't contain ``,`` ``(`` ``)`` or ``=``; build such facts with ``Fact.of``.
        """
        text = text.strip()
        name, sep, rest = text.partition("(")
        name = name.strip()

        if not name or (sep and not rest.endswith(")")) or "=" in name or ")" in name:
            raise ValueError(f"Not a fact: {text!r} (expected name(key=value, ...))")

        args = _fact_arguments(rest, sep, text)

        return cls(name, tuple(args))

    @property
    def kwargs(self) -> dict[str, str]:
        """The arguments as a new dict."""
        return dict(self.args)

    def matches(self, other: Fact) -> bool:
        """True if ``other`` satisfies this fact used as a pattern.

        Same name and argument names; each value equal, or ``*`` in this fact.
        """
        if self.name != other.name or len(self.args) != len(other.args):
            return False

        return all(
            mine_key == their_key and mine in (WILDCARD, theirs)
            for (mine_key, mine), (their_key, theirs) in zip(self.args, other.args, strict=True)
        )

    def __str__(self) -> str:
        """Format as ``name(key=value, ...)``."""
        inner = ", ".join(f"{key}={value}" for key, value in self.args)

        return f"{self.name}({inner})"


@dataclass(frozen=True)
class Target:
    """An action or explanation target: a widget id plus an optional element path.

    Written as ``widget`` or ``widget/element``, e.g. ``shot_list/row[<shot>]``.
    """

    widget: str
    element: str | None = None
    source: str | None = field(default=None, compare=False)
    """Where the widget is defined when written with a scheme (``qml:...#w``) or as a dotted
    Python class path; ``widget`` is then the short id. Not part of a target's identity."""

    @classmethod
    def parse(cls, text: str) -> Target:
        """Parse a target address. Raises ``ValueError`` if it names no widget."""
        if not text or text.startswith(("/", "#")):
            raise ValueError(f"Target has no widget id: {text!r}")

        # wanna-split: ignore[WS201]  # a two-line check; a helper would only rename it
        ref = parse_reference(text)

        if not ref.widget:
            raise ValueError(f"Target has no widget id: {text!r}")

        return cls(ref.widget, ref.element, ref.source)

    @property
    def reference(self) -> str | None:
        """The scheme-qualified text ``clew lint`` checks, or ``None`` for a catalog id."""
        if self.source is None:
            return None

        return self.source if self.element is None else f"{self.source}/{self.element}"

    @classmethod
    def parse_address(cls, text: str) -> Target:  # noqa: DC04 - called by the host
        """Parse a widget, a named element, or a keyed row address from a host."""
        if not isinstance(text, str) or not _TARGET_ADDRESS.fullmatch(text.strip()):
            raise ValueError(
                f"bad target {text!r}: use 'widget', 'widget/element' or 'widget/element[key]'"
            )

        return cls.parse(text.strip())

    @property
    def element_address(self) -> tuple[str | None, str | None]:
        """Return the top-level element name and optional row key."""
        if self.element is None:
            return None, None

        name, bracket, key = self.element.partition("[")
        top_level = name.split("/", 1)[0]

        return top_level, key[:-1] if name == top_level and bracket and key.endswith("]") else None

    def __str__(self) -> str:
        """Format as ``widget`` or ``widget/element``."""
        return self.widget if self.element is None else f"{self.widget}/{self.element}"


class WidgetChangeKind(enum.StrEnum):
    """What a step does to a widget."""
    SHOW = "show"
    HIDE = "hide"
    COLLAPSE = "collapse"
    EXPAND = "expand"


@dataclass(frozen=True)
class WidgetChange:
    """One widget change a step causes once it is done.

    ``next_to`` is an optional placement hint for ``show``; without it the app uses the
    widget's default spot.
    """

    kind: WidgetChangeKind
    widget: str
    next_to: str | None = None


@dataclass(frozen=True)
class Placement:
    """Optional host-only hint: where ``widget`` would fit best when it is shown.

    ClewKit never decides placement. The tracker passes these to the driver beside the counted
    ``changes`` (even for a widget that is already open); the host may use, adjust or ignore them.
    """

    widget: str
    next_to: str


@dataclass(frozen=True)
class Screen:
    """Which widgets are visible (collapsed ones included) and which of them are collapsed."""

    visible: frozenset[str] = frozenset()
    collapsed: frozenset[str] = frozenset()

    def apply(self, changes: Iterable[WidgetChange]) -> Screen:
        """The screen after the given widget changes."""
        visible, collapsed = set(self.visible), set(self.collapsed)

        for change in changes:
            match change.kind:
                case WidgetChangeKind.SHOW | WidgetChangeKind.EXPAND:
                    visible.add(change.widget)
                    collapsed.discard(change.widget)
                case WidgetChangeKind.HIDE:
                    visible.discard(change.widget)
                    collapsed.discard(change.widget)
                case WidgetChangeKind.COLLAPSE:
                    visible.add(change.widget)
                    collapsed.add(change.widget)

        return Screen(frozenset(visible), frozenset(collapsed))


@dataclass(frozen=True)
class Step:
    """One move in a scenario. Every part except ``id`` is optional.

    - ``action`` / ``look``: the Gherkin ``When`` and "looks at" text (indexed for search).
    - ``action_target`` / ``explanation_target``: where to act and where to look. No explanation
      target means "look at the action target".
    - ``action_tip`` / ``explanation_tip``: explanatory text for each.
    - ``slots``: data-slot placeholder names (without angle brackets) used by this step.
    """

    id: str
    requires: frozenset[Fact] = frozenset()
    results_in: frozenset[Fact] = frozenset()
    action: str | None = None
    look: str | None = None
    action_target: Target | None = None
    explanation_target: Target | None = None
    action_tip: str | None = None
    explanation_tip: str | None = None
    changes: tuple[WidgetChange, ...] = ()
    slots: frozenset[str] = frozenset()
    allow_moves: bool = False  # noqa: DC06 - read by the host driver
    """Set by the tracker after the user agreed to a temporary move of panels they placed."""
    placements: tuple[Placement, ...] = ()
    """Set by the tracker on the step it hands the driver; never authored, indexed or ranked."""
    user_input: bool = False
    """In a walkthrough, only observed results can complete this personal action."""
    phrases: tuple[str, ...] = ()
    examples: tuple[tuple[str, str], ...] = ()
    """``(language, phrase)`` for each ``# example(<language>):`` line."""
    """Plain requests written as # example: comments under this step's anchor."""
    wait_for_result: bool = False
    """Complete by observing external results without calling the driver to execute."""
    repeatable: bool = True
    """False requires consent before repeating a completed action."""
    repeat_message: str | None = None
    repeat_confirm: str | None = None
    output_slots: frozenset[str] = frozenset()
    """Bare slot names generated by this step's declared results."""
    attempt_id: str | None = field(default=None, compare=False)
    """Runtime identifier the host can use to correlate a dispatched action with its result."""

    repeat_confirm_tip: str | None = None
    """Description of the one repeat the confirmation button authorizes."""

    def with_placements(self) -> Step:
        """A copy for a driver: the changes without ``next_to``, the hints as ``placements``.

        For hosts that run authored steps directly (``replay``); the tracker does the same, using
        the library's hints too.
        """
        hints = tuple(
            Placement(c.widget, c.next_to)
            for c in self.changes
            if c.kind is WidgetChangeKind.SHOW and c.next_to
        )
        plain = tuple(WidgetChange(c.kind, c.widget) for c in self.changes)

        return replace(self, changes=plain, placements=self.placements or hints)

    @property
    def look_target(self) -> Target | None:  # noqa: DC08 - read by the host (drivers.py)
        """Where the user should look: the explanation target if given, else the action target."""
        return (
            self.explanation_target if self.explanation_target is not None else self.action_target
        )


@dataclass(frozen=True)
class Chunk:
    """A named run of consecutive step ids forming one unit of work."""

    name: str
    step_ids: tuple[str, ...]


@dataclass(frozen=True)
class Scenario:
    """A human-written walkthrough of a task.

    ``start`` is the set of widgets visible before the first step. ``examples`` holds the
    rows of the Gherkin ``Examples`` table (slot name -> sample value).
    """

    name: str
    steps: tuple[Step, ...]
    chunks: tuple[Chunk, ...] = ()
    start: frozenset[str] = frozenset()
    examples: tuple[Mapping[str, str], ...] = ()
    feature: str | None = None
    visibility: Visibility = field(default_factory=Visibility)
    example_visibility: tuple[Visibility, ...] = ()
    """Visibility in original row order, or empty when every row uses the default."""

    def step(self, step_id: str) -> Step:
        """Return the step with ``step_id``. Raises ``KeyError`` if there is none."""
        for step in self.steps:
            if step.id == step_id:
                return step

        raise KeyError(step_id)

    def screens(self) -> tuple[Screen, ...]:
        """Replay ``start`` + each step's changes.

        Returns ``len(steps) + 1`` screens: ``screens()[i]`` is the screen before step ``i``
        (and after step ``i - 1``); the last one is the screen after the final step.
        """
        screen = Screen(self.start)
        out = [screen]

        for step in self.steps:
            screen = screen.apply(step.changes)
            out.append(screen)

        return tuple(out)


class PinScope(enum.StrEnum):
    """How much of a widget a pin protects.

    ``layout``: can't be moved, resized, closed, collapsed, tabbed into or split from.
    ``all``: also no content changes (selection, filters, scrolling).
    """

    LAYOUT = "layout"  # noqa: DC06 - enum value, looked up by value (PinScope("layout"))
    ALL = "all"


@dataclass(frozen=True)
class Pin:
    """A runtime user lock on a widget or part of one. Never part of scenarios."""

    target: Target
    scope: PinScope = PinScope.ALL

    def blocks_content(self, target: Target) -> bool:
        """Whether a content change could touch the pinned widget, element, or row."""
        if self.scope is not PinScope.ALL or self.target.widget != target.widget:
            return False

        pinned_element, pinned_key = self.target.element_address
        element, key = target.element_address

        if pinned_element is None or element is None:
            return True

        if pinned_element != element:
            return False

        # An unbound row could still resolve to the pinned row.
        return pinned_key is None or key is None or key == pinned_key or ("<" in key and ">" in key)

    def to_json(self) -> dict[str, str]:
        """Return the pin as JSON-compatible data."""
        return {"target": str(self.target), "scope": self.scope.value}


@dataclass(frozen=True)
class ObservedState:
    """What a driver reports about the live UI.

    ``visible`` holds every open widget, collapsed ones included; ``collapsed`` is the
    subset that is collapsed. ``selection`` maps a kind (e.g. ``shot``) to the selected value.
    """

    visible: frozenset[str] = frozenset()
    collapsed: frozenset[str] = frozenset()
    pins: frozenset[Pin] = frozenset()
    selection: Mapping[str, str] = field(default_factory=dict)
    facts: frozenset[Fact] = frozenset()
    kept_open: frozenset[str] = frozenset()
    """Widgets the user deliberately opened or expanded by hand. A step's *optional* ``hide`` or
    ``collapse`` of one of them is declined before it is counted or asked about. Required targets
    always stay visible regardless."""
    placed: Mapping[str, str] = field(default_factory=dict)
    """Optional. Widgets the user moved by hand, each with one widget now beside it. A host that
    reports these lets the user save the position as a step layout."""

    def has(self, fact: Fact) -> bool:
        """True if some observed fact satisfies ``fact`` (wildcards in ``fact`` match anything)."""
        return fact in self.facts or any(fact.matches(known) for known in self.facts)

    def missing(self, facts: Iterable[Fact]) -> frozenset[Fact]:
        """The given facts that are not currently true (honouring wildcards, see ``has``)."""
        return frozenset(fact for fact in facts if not self.has(fact))

    def is_pinned(self, widget: str) -> bool:  # noqa: DC04 - used by the host tests
        """Whether any pin is on ``widget`` or a part of it."""
        return any(pin.target.widget == widget for pin in self.pins)


# wanna-split: ignore[WS201]  # parsing and checking one argument list
def _fact_arguments(rest: str, sep: str, text: str) -> list[tuple[str, str]]:
    """Parse ``key=value, ...`` from what follows the ``(`` of the fact ``text``, if any."""
    inner = rest[:-1].strip() if sep else ""
    args: list[tuple[str, str]] = []

    if inner:
        for part in inner.split(","):
            key, eq, value = part.partition("=")
            key, value = key.strip(), value.strip()

            if not eq or not key or not value or "(" in part or ")" in part:
                raise ValueError(f"Not a fact: {text!r} (bad argument {part.strip()!r})")

            args.append((key, value))

    if len({key for key, _ in args}) != len(args):
        raise ValueError(f"Not a fact: {text!r} (repeated argument)")

    return args
