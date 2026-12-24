"""Frozen inputs and externally visible results for the local text planner."""

import csv
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from clew import Fact, ObservedState, Planner, RankingConfig, SearchIndex, load_library

FIXTURES = Path(__file__).parent / "fixtures" / "text_requests"


def read_cases(name):
    with (FIXTURES / name).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src, delimiter="\t", quoting=csv.QUOTE_NONE))


def records(name):
    lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    items = [json.loads(line) for line in lines]
    result = {r["name"]: r for r in items}
    assert len(result) == len(items), f"Duplicate key in {name}"
    return result


REQUESTS = read_cases("requests.tsv")
EXAMPLES = read_cases("examples.tsv")
OUTCOMES = records("outcomes.jsonl")
SCREENS = records("screens.jsonl")
SUCCESSES = [r for r in REQUESTS if r["outcome"] in OUTCOMES]
REFUSALS = [r for r in REQUESTS if r["outcome"] == "refuse"]
WITHDRAWALS = {
    r["request"] for r in REFUSALS
    if r["case"] in {
        "prior-challenge-Retract playback",
        "prior-reserved-Reserved 5",
        "prior-new-Quote and play requires stopping",
        "rewrite-056",
    }
}
SUPPORTED = [
    r for r in REQUESTS if r["suite"] in ("replay", "targeted") and r["outcome"] != "refuse"
]


def modifiers(request):
    """Keep the original objects but change permission, scope, conditions or timing."""
    command = request.rstrip(".!?")
    return (
        "Do not " + request,
        command + " then delete it",
        command + " unless I approve",
        command + " tomorrow",
    )


def initial(case):
    """Return a fresh observation. Never let one test change the next one's selection."""
    row = SCREENS[case["screen"]]
    return ObservedState(
        visible=frozenset(row["visible"]),
        selection=dict(row["selection"]),
        facts=frozenset(Fact.of(name, **args) for name, args in row["facts"]),
    )


class UnexpectedAI:
    """A success must still take the local route when a host has installed AI plugins."""

    def itemize(self, request):
        pytest.fail(f"Asked a model to split {request!r}")

    def judge(self, intent, candidates):
        pytest.fail(f"Asked a model to judge {intent!r}")

    def fill(self, facts, intent, pins):
        pytest.fail(f"Unexpected general gap fill for {intent!r}")


class Choice(UnexpectedAI):
    """The host can choose an ID. The planner must verify it before acting."""

    def __init__(self):
        self.calls = []

    def choose(self, slot, intent, state):
        self.calls.append(slot)
        return {"project": state.selection.get("project", "ORBIT"), "shot": "sh0010"}


def make_planner(library, index, resolve, *, with_itemizer=True):
    # The refusal study measures local plans only. With a splitter, an unrelated
    # request can legitimately be handed to the host for separate handling.
    return Planner(
        library,
        index,
        config=RankingConfig(use_meaning=False),
        itemizer=UnexpectedAI() if with_itemizer else None,
        judge=UnexpectedAI(),
        resolve_phrase=resolve,
        text_slots=("body",),
    )


@dataclass(frozen=True)
class Planners:
    success: Planner
    refusal: Planner


def planners(directory, resolve):
    library = load_library(directory)
    index = SearchIndex.build(library)
    return Planners(
        make_planner(library, index, resolve),
        make_planner(library, index, resolve, with_itemizer=False),
    )


def check_steps(steps, expected):
    """Avoid depending on scores, search order or which example justified a step."""
    refs = [item.ref for item in steps]
    wanted = [s["ref"] for s in expected["steps"]]
    assert refs == wanted, f"Planned {refs}, expected {wanted}"
    for item, want in zip(steps, expected["steps"], strict=True):
        assert item.step is not None, item.ref
        look = item.step.look_target
        fields = {
            "target": str(item.step.action_target) if item.step.action_target else None,
            "look": str(look) if look else None,
            "guard": item.guard,
            "answer": item.answer,
            "results": sorted(map(str, item.facts)),
        }
        expected_fields = {"guard": {}, "results": [], **want}
        for name, value in fields.items():
            required = expected_fields.get(name)
            assert value == required, f"{item.ref} {name} was {value!r}, expected {required!r}"


def check_refusal(planner, text, state):
    assert_refusal(planner.plan_request(text, state), text)


def assert_refusal(plan, text):
    withdrawn = text in WITHDRAWALS
    assert plan.cancelled == withdrawn, text
    assert plan.path == ([] if withdrawn else ["GAP"]), f"Proposed {plan.path} for {text!r}"
    assert not plan.bindings, f"Bound {plan.bindings} for {text!r}"
    if withdrawn:
        assert not plan.handoff and not plan.batch_called
