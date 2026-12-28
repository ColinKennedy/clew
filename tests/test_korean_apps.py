"""The four example apps, asked all 192 requests in Korean.

Only the last test uses the optional model. It is skipped if the model is not on this computer.
CI downloads it in a job of its own, with ``CLEW_TEST_EXAMPLE_MODEL=1``.
"""

import csv
import os
from collections import Counter, defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from clew import Planner, PlanStatus, PlanTracker, SearchIndex
from clew._nearest import prepare
from clew.index import EXAMPLE_MODEL, Embedder, ExampleVectors
from clew.plugins import GapFiller
from clew.session import Session
from test_outcome_projects import CASES, PROJECTS, ROOT, Case, Driver

REFUSED = defaultdict(list)


def _table(name: str) -> list[list[str]]:
    with (ROOT / name).open(encoding="utf-8", newline="") as file:
        return list(csv.reader(file, delimiter="\t"))


# Stays here because it needs _table at import.
REQUESTS = dict(_table("korean.tsv"))  # colint: ignore[STY-004]

# Stays here because it needs _table at import.
for _app, _request in _table("korean-refused.txt"):  # colint: ignore[STY-004]
    REFUSED[_app].append(_request)


def _outcome(planner: Planner, case: Case) -> str:
    """How a request ended: "ran right", "asked right", "ran wrong", "asked wrong" or "refused"."""
    driver = Driver(case.project, case.start)
    session = Session(
        planner, PlanTracker(driver, library=planner.lib), filler=Mock(spec=GapFiller)
    )
    plan = session.propose(REQUESTS[case.case]).plan

    if plan.gaps or not plan.steps:
        return "refused"

    session.approve()
    right = session.state is not None and session.state.status is PlanStatus.DONE

    try:
        case.check_result(driver)
    except (AssertionError, KeyError):  # A refused case has no target record.
        right = False

    how = "asked" if plan.requires_review else "ran"

    return f"{how} {'right' if right and case.result != '-' else 'wrong'}"


def test_every_request_is_translated() -> None:
    """Keep translated examples aligned with every source request."""
    assert {"case", *(case.case for case in CASES)} == set(REQUESTS)
    assert set(REFUSED) == {project.name for project in PROJECTS}
    assert not {r for rows in REFUSED.values() for r in rows}.intersection(REQUESTS.values())


def test_example_lines_alone_never_do_the_wrong_thing() -> None:
    """Prevent example-only matching from selecting a different action."""
    outcomes = Counter(_outcome(case.project.planner, case) for case in CASES)
    assert {"ran right", "refused"} == outcomes.keys()
    assert outcomes["ran right"] >= 21


def _ask_all(vectors: ExampleVectors | None = None) -> tuple[Counter[str], str]:
    planners = {}

    for project in PROJECTS:
        base = project.planner
        config = replace(
            base.config,
            refused_requests=tuple(REFUSED[project.name]),
            example_model=vectors.embedder.model_name if vectors else None,
        )

        if vectors:
            assert prepare(base.lib.scenarios, config, vectors, REQUESTS.values())

        planners[project.name] = Planner(
            base.lib.scenarios,
            SearchIndex.build(base.lib.scenarios, examples=vectors),
            config,
            resolve_phrase=base.resolve_phrase,
        )

    results = {case.case: _outcome(planners[case.project.name], case) for case in CASES}
    outcomes = Counter(results.values())
    summary = f"{dict(outcomes)} " + "; ".join(
        f"{case} {REQUESTS[case]}: {result}"
        for case, result in results.items()
        if result.endswith("wrong")
    )
    print(summary)

    return outcomes, summary


def test_similar_wording_asks_before_doing_the_wrong_thing() -> None:
    """Ask before acting on similar but uncertain wording."""
    outcomes, summary = _ask_all()
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert 0 == outcomes["ran wrong"], summary
    assert outcomes["ran right"] >= 60, summary
    assert outcomes["ran right"] + outcomes["asked right"] >= 84, summary
    assert outcomes["asked wrong"] <= 13, summary


def test_the_optional_model_finds_more() -> None:
    """The limits leave room for small differences between processors."""
    download = os.environ.get("CLEW_TEST_EXAMPLE_MODEL") == "1"
    embedder = Embedder(EXAMPLE_MODEL, download=download)

    if not download:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("warnings.warn", lambda *_args, **_options: None)

            if not embedder.available:
                pytest.skip(f"{EXAMPLE_MODEL} is not on this computer")

    outcomes, summary = _ask_all(ExampleVectors(embedder))
    # wanna-split: ignore[WS204]  # these assertions are the test
    assert outcomes["ran right"] + outcomes["asked right"] >= 87, summary
    assert outcomes["ran right"] >= 66, summary
    assert outcomes["ran wrong"] <= 3, summary
    assert outcomes["asked wrong"] <= 20, summary
