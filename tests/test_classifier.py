"""The turn classifier is an optional AI slot; without it a message during a plan is a pause."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from clew import Planner, Scenario, SearchIndex, Step
from clew.model import ObservedState
from clew.planning import Plan
from clew.plugins import TurnClassifier
from clew.session import Session, Turn
from clew.tracking import PlanTracker


class Recorder:
    """Turn classifier that records calls and gives a set answer."""

    def __init__(self, answer: Turn | RuntimeError | str) -> None:
        """Answer every message with ``answer``."""
        self.answer = answer
        self.calls: list[tuple[str, str]] = []

    def classify(self, message: str, plan: str) -> Turn:
        """Record the call, then return or raise the answer."""
        self.calls.append((message, plan))

        if isinstance(self.answer, Exception):
            raise self.answer

        return cast(Turn, self.answer)


def _make(classifier: Recorder | None = None) -> Session:
    # wanna-split: ignore[WS201]  # this is already the factory
    library = {"example": Scenario("example", (Step("open", action="Open it"),))}
    driver = SimpleNamespace(observe=ObservedState)
    session = Session(
        Planner(library, SearchIndex.build(library)),
        PlanTracker(driver),
        SimpleNamespace(),
        classifier=classifier,
    )
    session.start_plan(Plan(("open it", "read it"), (), 0))

    return session


def test_protocol_is_runtime_checkable() -> None:
    """Allow runtime checks for the classifier plugin contract."""
    assert isinstance(Recorder(Turn.RESUME), TurnClassifier)


def test_no_classifier_means_pause() -> None:
    """Treat an unclassified turn as a pause so progress is preserved."""
    assert _make().classify("what's the weather?") is Turn.PAUSE


def test_classifier_answer_is_used_with_the_active_plan() -> None:
    """Use the active plan when applying the classifier's decision."""
    classifier = Recorder(Turn.RESUME)
    session = _make(classifier)
    assert session.classify("back to it") is Turn.RESUME
    assert [("back to it", "open it → read it")] == classifier.calls


def test_failing_or_invalid_classifier_falls_back_to_pause() -> None:
    """Pause safely when classification fails or returns an unknown label."""
    assert _make(Recorder(RuntimeError("model down"))).classify("x") is Turn.PAUSE
    assert _make(Recorder("resume")).classify("x") is Turn.PAUSE  # a plain string is not a Turn
