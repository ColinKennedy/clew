"""In-memory fakes of the plugin interfaces, for tests and examples."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import replace

from clew.model import Fact, ObservedState, Pin, Screen, Step, WidgetChange, WidgetChangeKind
from clew.plugins import GapFillResult

__all__ = ["FakeDriver", "FakeGapFiller", "FakeReasoner"]


class FakeDriver:
    """Holds an ``ObservedState`` and applies each step's widget changes and *results in*.

    It does not check *requires* or pins: that is clewkit's job, not the driver's.

    ``deferred`` names facts that arrive asynchronously (e.g. ``finished``): a step's results
    with those names are held in ``pending`` until ``finish`` releases them, like a slow job.
    ``user`` simulates the user acting by hand between turns (a detour).
    """

    def __init__(self, state: ObservedState | None = None, deferred: Collection[str] = ()) -> None:
        """Start from ``state``; facts named in ``deferred`` arrive later."""
        self.state = state if state is not None else ObservedState()
        self.executed: list[Step] = []
        self.deferred = frozenset(deferred)
        self.pending: set[Fact] = set()

    def execute(self, step: Step) -> None:
        """Apply the step's layout changes and results, holding back deferred facts."""
        screen = Screen(self.state.visible, self.state.collapsed).apply(step.changes)
        later = {fact for fact in step.results_in if fact.name in self.deferred}
        self.pending |= later
        self.state = replace(
            self.state,
            visible=screen.visible,
            collapsed=screen.collapsed,
            facts=self.state.facts | (step.results_in - later),
        )
        self.executed.append(step)

    def observe(self) -> ObservedState:
        """Return the current fake screen."""
        return self.state

    def finish(self, *names: str) -> None:
        """Make held-back async facts true: all of them, or only those with these names."""
        done = {fact for fact in self.pending if not names or fact.name in names}
        self.pending -= done
        self.state = replace(self.state, facts=self.state.facts | done)

    def user(
        self,
        *,
        show: Iterable[str] = (),
        hide: Iterable[str] = (),
        collapse: Iterable[str] = (),
        expand: Iterable[str] = (),
        add: Iterable[Fact] = (),
        remove: Iterable[Fact] = (),
        pins: Collection[Pin] | None = None,
    ) -> None:
        """Simulate the user changing the UI by hand.

        ``remove`` takes fact patterns (``*`` matches any value); matching facts and the
        matching ``selection`` entries are dropped. ``pins`` replaces the pin set when given.
        """
        changes = [
            WidgetChange(kind, widget)
            for kind, widgets in (
                (WidgetChangeKind.SHOW, show),
                (WidgetChangeKind.HIDE, hide),
                (WidgetChangeKind.COLLAPSE, collapse),
                (WidgetChangeKind.EXPAND, expand),
            )
            for widget in widgets
        ]
        screen = Screen(self.state.visible, self.state.collapsed).apply(changes)
        patterns = tuple(remove)

        def gone(fact: Fact) -> bool:
            return any(fact == p or p.matches(fact) for p in patterns)

        selection = {
            kind: value
            for kind, value in self.state.selection.items()
            if not gone(Fact.of("selected", **{kind: value}))
        }
        self.state = replace(
            self.state,
            visible=screen.visible,
            collapsed=screen.collapsed,
            facts=frozenset(f for f in self.state.facts if not gone(f)) | frozenset(add),
            selection=selection,
            pins=self.state.pins if pins is None else frozenset(pins),
        )


class FakeReasoner:
    """Deterministic reasoner.

    ``itemize`` returns a canned answer when the request is in ``itemized``, otherwise splits
    the request on ``" then "``. ``judge`` uses ``ranker`` if given, otherwise keeps the
    original order. All calls are recorded.
    """

    def __init__(
        self,
        itemized: Mapping[str, list[str]] | None = None,
        ranker: Callable[[str, Sequence[Sequence[Step]]], list[int]] | None = None,
    ) -> None:
        """Script the split of each request and, optionally, the candidate ranking."""
        self.itemized = dict(itemized or {})
        self.ranker = ranker
        self.calls: list[tuple[str, object]] = []

    def itemize(self, request: str) -> list[str]:
        """Return the scripted intents, or split the request on "then"."""
        self.calls.append(("itemize", request))

        if request in self.itemized:
            return list(self.itemized[request])

        return [part.strip() for part in request.split(" then ") if part.strip()]

    def judge(self, intent: str, candidates: Sequence[Sequence[Step]]) -> list[int]:
        """Rank with ``ranker``, or keep the candidates in the given order."""
        self.calls.append(("judge", intent))

        if self.ranker is not None:
            return self.ranker(intent, candidates)

        return list(range(len(candidates)))


class FakeGapFiller:
    """Makes the requested facts true on a ``FakeDriver``'s state.

    ``succeed=False`` simulates a gap-filler that reports failure and changes nothing.
    """

    def __init__(self, driver: FakeDriver, succeed: bool = True) -> None:
        """Fill gaps on ``driver``, or always fail when ``succeed`` is false."""
        self.driver = driver
        self.succeed = succeed
        self.calls: list[tuple[frozenset[Fact], str, frozenset[Pin]]] = []

    def fill(self, facts: Collection[Fact], intent: str, pins: Collection[Pin]) -> GapFillResult:
        """Record the call and add the requested facts to the driver's screen."""
        self.calls.append((frozenset(facts), intent, frozenset(pins)))

        if not self.succeed:
            return GapFillResult(ok=False, detail="fake failure")

        state = self.driver.state
        self.driver.state = replace(state, facts=state.facts | frozenset(facts))

        return GapFillResult(ok=True)
