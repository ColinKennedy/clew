"""The turn classifier is an optional AI slot; without it a message during a plan is a detour."""

from types import SimpleNamespace

from clew.model import ObservedState
from clew.planning import Plan
from clew.plugins import TurnClassifier
from clew.session import Session, Turn
from clew.tracking import PlanTracker


class Recorder:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def classify(self, message, plan):
        self.calls.append((message, plan))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def make(classifier=None):
    driver = SimpleNamespace(observe=ObservedState)
    session = Session(
        SimpleNamespace(), PlanTracker(driver), SimpleNamespace(), classifier=classifier
    )
    session.start_plan(Plan(("open it", "read it"), (), 0))
    return session


def test_protocol_is_runtime_checkable():
    assert isinstance(Recorder(Turn.RESUME), TurnClassifier)


def test_no_classifier_means_detour():
    assert make().classify("what's the weather?") is Turn.DETOUR


def test_classifier_answer_is_used_with_the_active_plan():
    classifier = Recorder(Turn.RESUME)
    session = make(classifier)
    assert session.classify("back to it") is Turn.RESUME
    assert classifier.calls == [("back to it", "open it → read it")]


def test_failing_or_invalid_classifier_falls_back_to_detour():
    assert make(Recorder(RuntimeError("model down"))).classify("x") is Turn.DETOUR
    assert make(Recorder("resume")).classify("x") is Turn.DETOUR  # a plain string is not a Turn
