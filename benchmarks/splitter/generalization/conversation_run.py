"""Time example requests and a scripted host retry without a model or GUI.

Use the test dependencies. For comparisons, place the other revision's
src on PYTHONPATH while keeping the same test cases and host code.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from test_outcome_projects import Case


import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import clew
from clew import PlanStatus, PlanTools, PlanTracker
from clew.session import Session
from clew.telemetry import annotate, span, traced


def samples() -> Iterator[tuple[str, Case, str, bool]]:
    """Yield (group, case, request, expected flag) samples from the tests."""
    tests = Path(__file__).resolve().parents[3] / "tests"

    with span("clew.bench.conversation_samples", clew_path=str(tests)):
        # NOTE: `tests/` helpers are importable only once `tests/` is on the import path.
        from test_conversation_handoff import BY_ID, PAIRS, SEQUENCES, UNCERTAIN

    for row in PAIRS:
        case = BY_ID[row["case"]]

        yield "plain", case, case.request, True

        for group in ("casual", "rambling"):
            yield group, case, row[group], True

        yield "withdrawn", case, case.request + ". Actually, never mind.", False

    for key, group, text in UNCERTAIN:
        yield group, BY_ID[key], text, False

    for row in SEQUENCES:
        case = BY_ID[row["case"]]

        yield "sequence", case, row["clear"], True

        yield "uncertain sequence", case, row["uncertain"], False


def trial(
    group: str, case: Case, text: str, actionable: bool
) -> tuple[str, int, None] | tuple[str, int, int]:
    """Time the public call, including automatic execution and excluding setup."""
    # NOTE: `tests/` helpers are importable only once `tests/` is on the import path.
    from checks import record, records
    from request_suite import UnexpectedAI
    from test_outcome_projects import Driver

    planner = case.project.planner
    driver = Driver(case.project, case.start)
    before = driver.observe()
    tools = PlanTools(
        Session(planner, PlanTracker(driver, library=planner.lib), filler=UnexpectedAI())
    )
    tools.configure_auto_run(10)
    start = perf_counter_ns()
    result = tools.propose_plan(text)
    elapsed = perf_counter_ns() - start
    plan = result["plan"]

    if any(event["kind"] == "auto_started" for event in records(result["events"])):
        if not (actionable and record(plan)["status"] == PlanStatus.DONE):
            raise RuntimeError(
                f"An auto-started plan did not finish an actionable request: {text!r}"
            )

        case.check_result(driver)

        return "local", elapsed, None

    if not (not driver.actions and before == driver.observe()):
        raise RuntimeError(f"The app changed before approval: {text!r}")

    if result["outcome"] == "cancelled":
        if not (group == "withdrawn" and plan is None):
            raise RuntimeError(f"Only a withdrawn request may be cancelled, with no plan: {text!r}")

        return "cancelled", elapsed, None

    plan = record(plan)

    if not (plan["coverage"] == "none" and plan["request"] == text):
        raise RuntimeError(f"Expected an uncovered plan for the request: {text!r}")

    packet = plan["matching"]["handoff"]

    if packet and not (packet["request"] == text and packet["reason"]):
        raise RuntimeError(f"The handoff lacks the request or a reason: {text!r}")

    if group == "rambling":
        # The test supplies the interpretation. No AI time or accuracy is inferred.
        start = perf_counter_ns()
        tools.discard_plan()
        retry = tools.propose_plan(case.request)
        total = elapsed + perf_counter_ns() - start

        if any(event["kind"] == "auto_started" for event in records(retry["events"])):
            if record(retry["plan"])["status"] != PlanStatus.DONE:
                raise RuntimeError("The retried plan auto-started but did not finish.")

            case.check_result(driver)

            return "host", elapsed, total

        if driver.actions:
            raise RuntimeError("The app ran actions although the retry did not auto-start.")

    return "host", elapsed, None


@traced("clew.bench.conversation")
def measure(repeat: int) -> None:
    """Time each sample `repeat` times and print the results per group."""
    annotate(clew_repeat=repeat)
    rows = list(samples())
    previous: dict[int, tuple[str, bool]] = {}
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    times: dict[str, list[float]] = defaultdict(list)
    retries: dict[str, list[float]] = defaultdict(list)

    for _ in range(repeat):
        for number, row in enumerate(rows):
            group = row[0]
            outcome, wall, retry = trial(*row)
            decision = outcome, retry is not None

            if previous.setdefault(number, decision) != decision:
                raise RuntimeError(f"Repeating the trial gave a different outcome: {row[2]!r}")

            counts[group][outcome] += 1
            times[group].append(wall / 1e6)

            if retry is not None:
                retries[group].append(retry / 1e6)

    print("group\trequests\tlocal\thost\tcancelled\tmedian_ms\trecovered\twith_retry_ms")

    for group, values in times.items():
        per_run = [counts[group][k] // repeat for k in ("local", "host", "cancelled")]
        retry_times = retries[group]
        print(
            group,
            len(values) // repeat,
            *per_run,
            round(median(values), 3),
            len(retry_times) // repeat,
            round(median(retry_times), 3) if retry_times else "-",
            sep="\t",
        )


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--repeat", type=int, default=5)
    n = args.parse_args().repeat

    if n < 1:
        args.error("--repeat must be positive")

    print("Testing", clew.__file__, flush=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
    measure(n)
