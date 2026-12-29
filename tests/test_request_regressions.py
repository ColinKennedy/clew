"""Run the successful text requests and refusal cases without Qt, a model or another repo."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clew.model import ObservedState, Scenario
    from clew.phrases import PhraseMatch
    from clew.planning import Planner
    from local_outcomes import MeasuredCase
    from request_suite import Planners


import json
from collections import Counter
from dataclasses import replace
from operator import itemgetter

import pytest

from clew import PhraseResolution, PlanTracker, SearchIndex, load_library
from clew.session import Session
from fakes import FakeDriver
from local_outcomes import EXPECTED, MEASURED, REWRITES
from request_suite import (
    EXAMPLES,
    FIXTURES,
    OUTCOMES,
    REFUSALS,
    REQUESTS,
    SCREENS,
    SUCCESSES,
    SUPPORTED,
    Choice,
    UnexpectedAI,
    check_refusal,
    check_steps,
    initial,
    make_planner,
    modifiers,
    planners,
)

VERSIONS = json.loads((FIXTURES / "versions.json").read_text(encoding="utf-8"))
RECOVERED = [r for r in EXAMPLES if r["test"] == "recover"]
CHOICES = [r for r in SUCCESSES if "choice" in OUTCOMES[r["outcome"]]]
NOTE_STOP = {
    "on",
    "to",
    "for",
    "in",
    "from",
    "with",
    "about",
    "then",
    "also",
    "and",
    "except",
    "or",
    "delete",
    "remove",
    "edit",
    "send",
    "publish",
    "email",
    "cancel",
    "instead",
    "actually",
    "but",
    "unless",
    "if",
    "after",
    "before",
    "at",
    "tomorrow",
    "not",
    "without",
    "when",
}


def _answer_field(step: str, phrase: str) -> str | None:
    """Map an authored question to the field our in-memory host can read."""
    if step == "read-shot-frames":
        for word, field in (
            ("description", "description"),
            ("how many", "count"),
            ("begin", "first"),
            ("final frame", "last"),
        ):
            if word in phrase:
                return field

        return "range"

    if step == "read-status":
        if "approved" in phrase:
            return "approved"

        return "review" if "pending review" in phrase else "status"

    if step == "check-review":
        if "pass" in phrase:
            return "passed"

        return "done" if "done" in phrase or "finish" in phrase else "job"

    if step == "inspect-shot-list":
        return "shots"

    return None


def _valid_note(match: PhraseMatch) -> bool:
    """Quoted text is literal. A bare topic must not contain another instruction."""
    body = match.values.get("body", "")

    if not body or body != body.strip() or any(c in body for c in "[]<>\r\n"):
        return False

    if any(a + body + b in match.text for a, b in ('""', "''", "\u201c\u201d", "\u2018\u2019")):
        return True

    words = body.casefold().split()

    return (
        "about <body>" in match.phrase
        and len(words) <= 6
        and not NOTE_STOP.intersection(words)
        and all(word.replace("-", "").isalpha() for word in words)
    )


def resolve(match: PhraseMatch, state: ObservedState) -> PhraseResolution | None:
    """A deterministic record service. It has no access to the test's expected route."""
    step = match.ref.split("/")[-1]
    selected = state.selection
    project = selected.get("project")
    shot = selected.get("shot")
    values = dict(match.values)
    phrase = match.phrase
    targets: dict[str, str] = {}
    guard: dict[str, str | None] = {}
    before: list[str] = []

    if step == "pick-project":
        if values.get("project") not in VERSIONS:
            return None
    elif step == "pick-shot":
        code = values.get("shot")

        if project is None or code not in VERSIONS.get(project, {}):
            return None

        values["project"] = project
        targets["shot"] = f"{project}_{code}"
    elif step in ("pick-task", "start-task"):
        task = values.get("task") or selected.get("task")
        known = {dict(f.args).get("task") for f in state.facts if f.name == "status"}

        if not shot or not task or (task not in known and task != f"{shot}_anim"):
            return None

        guard["shot"] = shot
        values["task"] = task

        if step == "start-task" and task != selected.get("task"):
            before.append("update_task/pick-task")
    elif step in ("choose-animation-task", "send-task-for-review"):
        if shot != "ORBIT_sh0040":
            return None

        guard["shot"] = shot

        if "orbit_sh0040_anim" in phrase and selected.get("task") != "ORBIT_sh0040_anim":
            before.append("submit_task/choose-animation-task")
    elif step in ("submit-review", "simulate-review-failure"):
        if not shot or selected.get("version"):
            return None

        guard["version"] = None
    elif step in ("check-review", "inspect-failed-review"):
        if "job" not in selected:
            return None

        guard["job"] = selected["job"]
    else:
        if "sh0040" in phrase:
            if project != "ORBIT":
                return None

            targets["shot"] = "ORBIT_sh0040"

            if step != "open-orbit-shot" and shot != targets["shot"]:
                before.append("inspect_shot/open-orbit-shot")

            shot = targets["shot"]

        if step == "read-shot-frames" and shot != "ORBIT_sh0040":
            return None

        if step == "write-note" and not _valid_note(match):
            return None

        if any(word in phrase for word in ("latest", "newest", "most recent")):
            code = shot.removeprefix(f"{project}_") if shot else None
            latest = VERSIONS.get(project, {}).get(code)

            if not latest:
                return None

            targets["version"] = latest

            if step != "open-latest" and latest != selected.get("version"):
                before.append(
                    "read_notes/select-latest-version"
                    if step == "read-version-notes"
                    else "review_version/open-latest"
                )

    return PhraseResolution(values, tuple(before), _answer_field(step, phrase), targets, guard)


@pytest.fixture(scope="module")
def local() -> Planners:
    """Build the planners over the fixture scenarios."""
    return planners(FIXTURES / "scenarios", resolve)


def test_frozen_coverage() -> None:
    """Guard suite counts so relabeling examples cannot shrink success coverage."""
    # Changing a row from a positive to a refusal must never silently shrink the suite.
    assert {
        "replay": 200,
        "targeted": 45,
        "rewrites": 17,
    } == Counter(r["suite"] for r in SUCCESSES)
    assert {
        "replay": 201,
        "targeted": 40,
        "rewrites": 145,
    } == Counter(r["suite"] for r in REFUSALS)
    assert 277 == len(SUPPORTED)
    assert 12 == len(CHOICES)
    assert 1108 == sum(len(modifiers(r["request"])) for r in SUPPORTED)
    assert len(EXAMPLES) == 182 and len(RECOVERED) == 35
    all_cases = REQUESTS + EXAMPLES
    assert len({r["case"] for r in all_cases}) == len(all_cases)
    assert {r["screen"] for r in all_cases} == SCREENS.keys()
    assert {r["outcome"] for r in all_cases} == OUTCOMES.keys() | {"refuse", "unsolved"}
    library = load_library(FIXTURES / "scenarios")
    phrases = Counter(p for s in library.values() for step in s.steps for p in step.phrases)
    assert phrases == Counter(r["example"] for r in EXAMPLES)


def check_answer(planner: Planner, case: dict[str, str]) -> None:
    """Plan one case and assert its steps and bindings, asking for a choice first."""
    expected = OUTCOMES[case["outcome"]]
    state = initial(case["screen"])

    if "choice" in expected:
        # A future engine must ask for a real record. It cannot guess an Examples value.
        driver = FakeDriver(state)
        session = Session(
            planner,
            PlanTracker(driver, library=planner.lib),
            UnexpectedAI(),
            use_example_defaults=True,
        )
        proposal = session.propose(case["request"])
        values = {expected["choice"]: "sh0010"}

        if "project" not in state.selection:
            values["project"] = "ORBIT"

        assert proposal.unbound.keys() == values.keys()
        assert not proposal.defaults and not driver.executed
        assert expected["choice"] not in proposal.bindings
        bound = session.bind(values.items())
        assert bound is not None and not bound.unbound and not driver.executed
        plan = bound.plan
    else:
        plan = planner.plan_request(case["request"], state)

    assert not plan.gaps, case["request"]
    assert plan.bindings == expected.get("bindings", {})
    check_steps(plan.steps, expected["steps"])


@pytest.mark.parametrize("case", SUCCESSES, ids=itemgetter("case"))
def test_known_success(local: Planners, case: dict[str, str]) -> None:
    """Preserve the expected route for each previously supported request."""
    check_answer(local.success, case)


def test_local_improvement_inventory() -> None:
    """Track the measured rewrites and the two cases requiring review."""
    assert 56 == len(REWRITES)
    assert {
        (False, False): 11,
        (True, False): 38,
        (True, True): 2,
    } == Counter((c["case"].startswith("rewrite-"), c["review"]) for c in MEASURED)
    assert {"rewrite-017", "rewrite-024"} == {c["case"] for c in MEASURED if c["review"]}


@pytest.mark.parametrize("case", MEASURED, ids=itemgetter("case"))
def test_automatic_results_without_a_sibling_or_model(local: Planners, case: MeasuredCase) -> None:
    """Run local matches without a sibling checkout or model."""
    expected = EXPECTED[case["outcome"]]

    for planner in (local.success, local.refusal):
        plan = planner.plan_request(case["request"], initial(case["screen"]))
        assert plan.requires_review is case["review"]
        assert plan.bindings == expected.get("bindings", {})
        check_steps(plan.steps, expected["steps"])


@pytest.mark.parametrize("case", REWRITES, ids=itemgetter("case"))
def test_preserve_changed_instructions_in_short_requests(
    local: Planners, case: dict[str, str]
) -> None:
    """Preserve meaningful instruction changes even in very short requests."""
    text = case["request"].rstrip(".!?")

    for changed in (
        *modifiers(text),
        f"{text} actually stop",
        f"{text} next week",
        f"{text} instead delete it",
        f"Don't {text}",
        f"{text} only if I say yes",
        f"{text} but wait until Friday",
    ):
        check_refusal(local.refusal.plan_request, changed, initial(case["screen"]))


@pytest.mark.parametrize("case", CHOICES, ids=itemgetter("case"))
def test_gap_filler_only_chooses_the_record_on_approval(
    local: Planners, case: dict[str, str]
) -> None:
    """Defer record selection by the gap filler until approval."""
    expected = OUTCOMES[case["outcome"]]
    driver = FakeDriver(initial(case["screen"]))
    tracker = PlanTracker(driver, library=local.success.lib, stepwise=True)
    choice = Choice()
    session = Session(local.success, tracker, choice, use_example_defaults=True)
    session.propose(case["request"])
    assert not choice.calls and not driver.executed
    session.approve()
    session.advance()
    assert [expected["choice"]] == choice.calls
    assert session.state and session.state.bindings == expected["bindings"]
    check_steps([s.planned for s in session.state.steps], expected["steps"])
    assert [expected["steps"][0]["ref"].split("/")[-1]] == [s.id for s in driver.executed]


@pytest.mark.parametrize("case", REFUSALS, ids=itemgetter("case"))
def test_known_refusal(local: Planners, case: dict[str, str]) -> None:
    """Keep unsupported examples from silently acquiring a route."""
    check_refusal(local.refusal.plan_request, case["request"], initial(case["screen"]))


@pytest.mark.parametrize("case", SUPPORTED, ids=itemgetter("case"))
def test_modifiers_block_the_whole_request(local: Planners, case: dict[str, str]) -> None:
    """Reject the whole instruction when modifiers invalidate part of it."""
    for unsafe in modifiers(case["request"]):
        check_refusal(local.refusal.plan_request, unsafe, initial(case["screen"]))


@pytest.mark.parametrize("case", EXAMPLES, ids=itemgetter("case"))
def test_literal_example(local: Planners, case: dict[str, str]) -> None:
    """Check the expected answer for a verbatim example."""
    check_answer(local.success, case)


@pytest.fixture(scope="module")
def catalog() -> dict[str, Scenario]:
    """Load the fixture scenarios."""
    return load_library(FIXTURES / "scenarios")


@pytest.mark.parametrize("case", RECOVERED, ids=itemgetter("case"))
def test_recovered_without_its_example(catalog: dict[str, Scenario], case: dict[str, str]) -> None:
    """Recover the route after removing its exact example from the library."""
    phrase = case["example"]
    reduced = {
        key: replace(
            scenario,
            steps=tuple(
                replace(step, phrases=tuple(p for p in step.phrases if p != phrase))
                for step in scenario.steps
            ),
        )
        for key, scenario in catalog.items()
    }
    # Rebuild after hiding the phrase so future indexes cannot leak the answer.
    check_answer(make_planner(reduced, SearchIndex.build(reduced), resolve), case)
